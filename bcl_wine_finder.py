import re
import subprocess
import sys
import time
from urllib.parse import urljoin

import pandas as pd
import streamlit as st
from playwright.sync_api import sync_playwright

BASE = 'https://www.bcliquorstores.com'
CATALOG = BASE + '/product-catalogue'
STORE = 'Tsawwassen (Store #98)'

st.set_page_config(page_title='Tsawwassen Red Wine Finder', layout='wide')
st.title('🍷 Tsawwassen Red Wine Finder')
st.caption('BCLIQUOR red wines • customer ratings • prices in CAD')


def launch_browser(playwright):
    options = dict(headless=True, args=['--no-sandbox', '--disable-dev-shm-usage'])
    try:
        return playwright.chromium.launch(**options)
    except Exception as first_error:
        # Streamlit Cloud installs the Playwright Python package, but may not
        # install its Chromium binary. Try installing that binary on demand.
        with st.spinner('Installing Chromium on the server (first run only)...'):
            result = subprocess.run(
                [sys.executable, '-m', 'playwright', 'install', 'chromium'],
                capture_output=True, text=True, timeout=180,
            )
        if result.returncode != 0:
            raise RuntimeError(
                'Chromium installation failed. ' + (result.stderr or result.stdout)[-1200:]
            ) from first_error
        return playwright.chromium.launch(**options)


def product_ids(html):
    # Extract from rendered page, including JSON-escaped URLs.
    html = html.replace('\\/', '/')
    return list(dict.fromkeys(re.findall(r'/product/(\d{3,9})(?!\d)', html)))


def parse_product(page, sku):
    url = f'{BASE}/product/{sku}'
    page.goto(url, wait_until='domcontentloaded', timeout=30000)
    page.wait_for_timeout(800)
    text = page.locator('body').inner_text(timeout=12000)
    title = page.locator('h1').first.inner_text(timeout=3000) if page.locator('h1').count() else sku
    ratings = re.search(r'([0-5](?:\.\d+)?)\s+from\s+([\d,]+)\s+ratings?', text, re.I)
    price = re.search(r'\$\s*(\d+\.\d{2})', text)
    return {
        'Wine': title.strip(), 'SKU': sku,
        'Price': float(price.group(1)) if price else None,
        'Rating': float(ratings.group(1)) if ratings else None,
        'Number of ratings': int(ratings.group(2).replace(',', '')) if ratings else 0,
        'Tsawwassen inventory': 'Not verified', 'Product link': url,
    }


with st.sidebar:
    st.header('Filters')
    bands = st.multiselect('Price bands (CAD)', ['Up to $20', '$20.01 to $30'],
                           default=['Up to $20', '$20.01 to $30'])
    min_count = st.number_input('More than this many ratings', min_value=0,
                                max_value=100000, value=40, step=10)
    min_rating = st.slider('Minimum average rating', 0.0, 5.0, 3.7, 0.1)
    pages_to_scan = st.number_input('Catalogue pages to scan (test with 2 first)',
                                    min_value=1, max_value=100, value=2)
    st.info('Store: ' + STORE + '. Stock availability is NOT verified in this version.')

if st.button('Find wines', type='primary'):
    if not bands:
        st.warning('Select at least one price band.')
        st.stop()
    diagnostic = []
    results = []
    ids = []
    progress = st.progress(0, text='Opening browser')
    try:
        with sync_playwright() as p:
            browser = launch_browser(p)
            try:
                context = browser.new_context(
                    user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                               'AppleWebKit/537.36 (KHTML, like Gecko) '
                               'Chrome/131.0.0.0 Safari/537.36',
                    viewport={'width': 1366, 'height': 900},
                    locale='en-CA',
                )
                page = context.new_page()
                for i in range(1, int(pages_to_scan) + 1):
                    url = CATALOG + f'?category=wine&type=red%20wine&sort=name.raw:asc&page={i}'
                    response = page.goto(url, wait_until='domcontentloaded', timeout=45000)
                    try:
                        page.wait_for_load_state('networkidle', timeout=12000)
                    except Exception:
                        pass
                    page.wait_for_timeout(2500)
                    html = page.content()
                    found = product_ids(html)
                    # Sometimes product cards only appear after scrolling.
                    if not found:
                        page.mouse.wheel(0, 1100)
                        page.wait_for_timeout(1800)
                        found = product_ids(page.content())
                    diagnostic.append(f'Catalogue page {i}: HTTP {response.status if response else "?"}, '
                                      f'{len(html)} HTML characters, {len(found)} product links, '
                                      f'title: {page.title()}')
                    ids.extend(found)
                    progress.progress(min(0.45, i / int(pages_to_scan) * 0.45),
                                      text=f'Catalogue page {i}/{pages_to_scan}')
                    if not found:
                        break
                ids = list(dict.fromkeys(ids))
                if ids:
                    for n, sku in enumerate(ids, 1):
                        try:
                            row = parse_product(page, sku)
                            price = row['Price']
                            if (price is not None and
                                ((price <= 20 and 'Up to $20' in bands) or
                                 (20 < price <= 30 and '$20.01 to $30' in bands)) and
                                row['Number of ratings'] > min_count and
                                row['Rating'] is not None and row['Rating'] >= min_rating):
                                row['Price band'] = 'Up to $20' if price <= 20 else '$20.01 to $30'
                                results.append(row)
                        except Exception as e:
                            if len(diagnostic) < 12:
                                diagnostic.append(f'Product {sku}: {type(e).__name__}: {e}')
                        progress.progress(0.45 + n / len(ids) * 0.55,
                                          text=f'Reading product {n}/{len(ids)}')
                context.close()
            finally:
                browser.close()
    except Exception as e:
        st.error(f'Browser automation could not complete: {type(e).__name__}: {e}')
    finally:
        progress.empty()

    if results:
        df = pd.DataFrame(results).sort_values(
            ['Rating', 'Number of ratings'], ascending=[False, False]
        )
        st.success(f'{len(df)} matching wines from {len(ids)} product pages checked. '
                   'Tsawwassen inventory is NOT verified.')
        st.dataframe(df[['Wine', 'Price band', 'Price', 'Rating', 'Number of ratings',
                         'Tsawwassen inventory', 'SKU', 'Product link']],
                     hide_index=True, use_container_width=True,
                     column_config={'Product link': st.column_config.LinkColumn('BCLIQUOR link')})
        st.download_button('Download list as CSV', df.to_csv(index=False).encode('utf-8'),
                           'tsawwassen_red_wines.csv', 'text/csv')
    else:
        st.warning(f'No qualifying wines found in {len(ids)} product links. '
                   'This does not mean none exist or that Tsawwassen has no stock.')
    with st.expander('Technical diagnostics', expanded=not bool(results)):
        st.code('\n'.join(diagnostic) or 'No catalogue diagnostics collected.', language='text')

st.caption('Independent prototype. Prices and ratings may change. Check stock with BCLIQUOR before visiting.')
