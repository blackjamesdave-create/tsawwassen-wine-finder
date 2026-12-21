"""BCLIQUOR wine finder. Browser automation is best-effort, not an inventory guarantee."""
import re
import subprocess
import sys
from urllib.parse import urljoin

import pandas as pd
import streamlit as st
from playwright.sync_api import sync_playwright

BASE = 'https://www.bcliquorstores.com'
CATALOG = BASE + '/product-catalogue'
STORE_NAME = 'TSAWWASSEN'

st.set_page_config(page_title='Tsawwassen Red Wine Finder', layout='wide')
st.title('🍷 Tsawwassen Red Wine Finder')
st.caption('Red wines • BCLIQUOR customer ratings • Tsawwassen Store #98')


def launch_browser(playwright):
    opts = {'headless': True, 'args': ['--no-sandbox', '--disable-dev-shm-usage']}
    try:
        return playwright.chromium.launch(**opts)
    except Exception as original:
        with st.spinner('Preparing Chromium on the server...'):
            installed = subprocess.run([sys.executable, '-m', 'playwright', 'install', 'chromium'],
                                       capture_output=True, text=True, timeout=180)
        if installed.returncode:
            raise RuntimeError('Chromium could not be installed: ' + installed.stderr[-900:]) from original
        return playwright.chromium.launch(**opts)


def ids_from_html(html):
    return list(dict.fromkeys(re.findall(r'/product/(\d{3,9})(?!\d)', html.replace('\\/', '/'))))


def extract_image(page):
    # Prefer product-specific metadata over site logos or decorative images.
    for selector in ['meta[property="og:image"]', 'meta[name="twitter:image"]']:
        loc = page.locator(selector).first
        if loc.count():
            val = loc.get_attribute('content')
            if val and not any(s in val.lower() for s in ['logo', 'placeholder', 'default']):
                return urljoin(BASE, val)
    for selector in ['img[src*="product"]', 'img[src*="bottle"]', 'img[src*="sku"]',
                     'img[data-src*="product"]']:
        loc = page.locator(selector).first
        if loc.count():
            val = loc.get_attribute('src') or loc.get_attribute('data-src')
            if val and not val.startswith('data:'):
                return urljoin(BASE, val)
    return ''


def parse_product(page, sku):
    url = f'{BASE}/product/{sku}'
    page.goto(url, wait_until='domcontentloaded', timeout=30000)
    page.wait_for_timeout(550)
    text = page.locator('body').inner_text(timeout=12000)
    heading = page.locator('h1').first
    title = heading.inner_text(timeout=3000).strip() if heading.count() else sku
    ratings = re.search(r'([0-5](?:\.\d+)?)\s+from\s+([\d,]+)\s+ratings?', text, re.I)
    price = re.search(r'\$\s*(\d+\.\d{2})', text)
    return {'Wine': title, 'SKU': sku, 'Price': float(price.group(1)) if price else None,
            'Rating': float(ratings.group(1)) if ratings else None,
            'Number of ratings': int(ratings.group(2).replace(',', '')) if ratings else 0,
            'Photo': extract_image(page), 'Tsawwassen bottles': None,
            'Stock status': 'Unverified', 'Product link': url}


def check_stock(page, sku):
    """Read store-specific stock only when clearly associated with TSAWWASSEN.

    Never infer stock from the total stores available or a nearby store.
    """
    page.goto(f'{BASE}/product/{sku}', wait_until='domcontentloaded', timeout=30000)
    page.wait_for_timeout(500)
    trigger = page.get_by_text('Where to Buy', exact=False).filter(visible=True).first
    if not trigger.count():
        return None, 'Unverified (Where to Buy unavailable)'
    trigger.click(timeout=6000)
    page.wait_for_timeout(800)
    dialog = page.get_by_role('dialog').first
    scope = dialog if dialog.count() and dialog.is_visible() else page
    # Try a location search, as demonstrated by the website's Where to Buy modal.
    fields = scope.locator('input:visible')
    selected = False
    for i in range(min(fields.count(), 8)):
        field = fields.nth(i)
        try:
            typ = (field.get_attribute('type') or '').lower()
            if typ in ('hidden', 'checkbox', 'radio'):
                continue
            field.fill('Tsawwassen', timeout=1800)
            page.wait_for_timeout(900)
            # Autocomplete must select the actual Store #98, not just typed text.
            options = page.get_by_text(re.compile(r'TSAWWASSEN\s*-\s*1319', re.I))
            if options.count():
                options.last.click(timeout=3000)
                selected = True
                break
            field.press('Enter', timeout=1500)
            page.wait_for_timeout(700)
            if 'TSAWWASSEN - 1319' in scope.inner_text(timeout=3000).upper():
                selected = True
                break
        except Exception:
            continue
    if not selected:
        return None, 'Unverified (store selection failed)'
    page.wait_for_timeout(1000)
    content = scope.inner_text(timeout=6000)
    # Match the stock quantity in the Tsawwassen store card only.
    match = re.search(r'\bTSAWWASSEN\b(?:(?!\bOCEAN PARK\b|\bSURREY\b|\bDELTA\s+CENTRE\b).){0,400}?\b(\d+)\s+IN STOCK\b',
                      content, re.I | re.S)
    if match:
        quantity = int(match.group(1))
        return quantity, 'In stock' if quantity > 0 else 'Out of stock'
    # Some products may explicitly list no stock.
    if re.search(r'\bTSAWWASSEN\b.{0,220}\bOUT OF STOCK\b', content, re.I | re.S):
        return 0, 'Out of stock'
    return None, 'Unverified (no Tsawwassen quantity found)'


with st.sidebar:
    st.header('Filters')
    bands = st.multiselect('Price bands (CAD)', ['Up to $20', '$20.01 to $30'],
                           default=['Up to $20', '$20.01 to $30'])
    minimum = st.number_input('More than this many ratings', 0, 100000, 40, step=10)
    stars = st.slider('Minimum average rating', 0.0, 5.0, 3.7, 0.1)
    pages_to_scan = st.number_input('Catalogue pages to scan', 1, 100, 2)
    verify = st.checkbox('Check Tsawwassen inventory', value=True)
    min_bottles = st.number_input('Minimum bottles in stock', 1, 1000, 1, disabled=not verify)
    only_confirmed = st.checkbox('Show only confirmed in stock', value=True, disabled=not verify)
    st.caption('Start with 2 pages to test. More pages will take longer.')

if st.button('Find wines', type='primary'):
    if not bands:
        st.warning('Choose at least one price band.')
        st.stop()
    progress = st.progress(0, text='Opening browser')
    diagnostics, results, skus = [], [], []
    try:
        with sync_playwright() as playwright:
            browser = launch_browser(playwright)
            try:
                context = browser.new_context(viewport={'width': 1366, 'height': 900},
                                              locale='en-CA',
                                              user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                                                         'AppleWebKit/537.36 Chrome/131.0 Safari/537.36')
                tab = context.new_page()
                for i in range(1, int(pages_to_scan) + 1):
                    url = CATALOG + f'?category=wine&type=red%20wine&sort=name.raw:asc&page={i}'
                    response = tab.goto(url, wait_until='domcontentloaded', timeout=45000)
                    try:
                        tab.wait_for_load_state('networkidle', timeout=12000)
                    except Exception:
                        pass
                    tab.wait_for_timeout(1600)
                    found = ids_from_html(tab.content())
                    if not found:
                        tab.mouse.wheel(0, 1200)
                        tab.wait_for_timeout(1200)
                        found = ids_from_html(tab.content())
                    diagnostics.append(f'Catalogue page {i}: HTTP {response.status if response else "?"}, '
                                       f'{len(found)} product links')
                    skus.extend(found)
                    progress.progress(0.15 * i / int(pages_to_scan), text=f'Catalogue page {i}')
                    if not found:
                        break
                skus = list(dict.fromkeys(skus))
                for index, sku in enumerate(skus, 1):
                    try:
                        row = parse_product(tab, sku)
                        price = row['Price']
                        if (price is not None and
                            ((price <= 20 and 'Up to $20' in bands) or
                             (20 < price <= 30 and '$20.01 to $30' in bands)) and
                            row['Rating'] is not None and row['Rating'] >= stars and
                            row['Number of ratings'] > minimum):
                            results.append(row)
                    except Exception as exc:
                        if len(diagnostics) < 12:
                            diagnostics.append(f'Product {sku}: {type(exc).__name__}: {exc}')
                    progress.progress(0.15 + 0.55 * index / max(len(skus), 1),
                                      text=f'Reading ratings {index}/{len(skus)}')
                # Only check inventory for wines already matching price and ratings.
                if verify:
                    for index, row in enumerate(results, 1):
                        try:
                            count, status = check_stock(tab, row['SKU'])
                            row['Tsawwassen bottles'] = count
                            row['Stock status'] = status
                        except Exception as exc:
                            row['Stock status'] = 'Unverified (lookup error)'
                            if len(diagnostics) < 15:
                                diagnostics.append(f'Inventory {row["SKU"]}: {type(exc).__name__}: {exc}')
                        progress.progress(0.70 + 0.30 * index / max(len(results), 1),
                                          text=f'Checking Tsawwassen {index}/{len(results)}')
                context.close()
            finally:
                browser.close()
    except Exception as exc:
        st.error(f'Browser automation failed: {type(exc).__name__}: {exc}')
    finally:
        progress.empty()

    if results:
        df = pd.DataFrame(results)
        df['Price band'] = df['Price'].apply(lambda x: 'Up to $20' if x <= 20 else '$20.01 to $30')
        confirmed = df['Tsawwassen bottles'].fillna(0) >= min_bottles if verify else pd.Series(False, index=df.index)
        shown = df[confirmed].copy() if verify and only_confirmed else df.copy()
        shown = shown.sort_values(['Rating', 'Number of ratings'], ascending=[False, False])
        st.write(f'**{len(df)} wines** meet price/rating filters; '
                 f'**{int(confirmed.sum())} confirmed** with at least {min_bottles} bottle(s) at Tsawwassen.'
                 if verify else f'**{len(df)} wines** meet price/rating filters; inventory not checked.')
        if shown.empty:
            st.warning('No confirmed inventory was found. This may mean the store lookup failed, '
                       'not that Tsawwassen has no stock. Uncheck "Show only confirmed in stock" '
                       'to see the qualifying wines and their verification status.')
        else:
            st.dataframe(shown[['Photo', 'Wine', 'Price band', 'Price', 'Rating', 'Number of ratings',
                                'Tsawwassen bottles', 'Stock status', 'Product link']],
                         hide_index=True, use_container_width=True,
                         column_config={
                             'Photo': st.column_config.ImageColumn('Bottle photo', width='small'),
                             'Product link': st.column_config.LinkColumn('BCLIQUOR product'),
                             'Price': st.column_config.NumberColumn('Price (CAD)', format='$%.2f'),
                             'Tsawwassen bottles': st.column_config.NumberColumn('Bottles', format='%d'),
                         })
            st.download_button('Download displayed wines as CSV', shown.to_csv(index=False).encode('utf-8'),
                               'tsawwassen_red_wines.csv', 'text/csv')
        if verify:
            with st.expander('Inventory verification details'):
                st.dataframe(df[['Wine', 'Tsawwassen bottles', 'Stock status']], hide_index=True)
    else:
        st.warning(f'No qualifying wines found among {len(skus)} product links scanned.')
    with st.expander('Technical diagnostics', expanded=not bool(results)):
        st.code('\n'.join(diagnostics) or 'No diagnostics recorded.', language='text')

st.caption('Independent prototype. Inventory may change. BCLIQUOR recommends calling the store to confirm stock.')
