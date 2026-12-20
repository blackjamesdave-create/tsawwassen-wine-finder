"""BCLIQUOR red wine finder. Run: pip install streamlit requests beautifulsoup4 playwright pandas; playwright install chromium; streamlit run bcl_wine_finder.py"""
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urljoin
import pandas as pd
import requests
from bs4 import BeautifulSoup
import streamlit as st

BASE = 'https://www.bcliquorstores.com'
CATALOG = BASE + '/product-catalogue'
HEADERS = {'User-Agent': 'Mozilla/5.0 (compatible; personal-wine-finder/1.0)'}

@st.cache_data(ttl=1800, show_spinner=False)
def catalog_page(page, low, high):
    params = {'category':'wine','type':'red wine','sort':'currentPrice:asc','page':page}
    response = requests.get(CATALOG, params=params, headers=HEADERS, timeout=25)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, 'html.parser')
    products = {}
    for a in soup.select('a[href*="/product/"]'):
        m = re.search(r'/product/(\d+)', a.get('href',''))
        if not m: continue
        sku = m.group(1)
        # Find smallest containing product card with a price and a product title.
        node = a
        for _ in range(6):
            if not node.parent: break
            node = node.parent
            text = node.get_text(' ', strip=True)
            if re.search(r'\$\s*\d+\.\d{2}', text) and 20 < len(text) < 1100:
                prices = re.findall(r'\$\s*(\d+\.\d{2})', text)
                if prices:
                    price = float(prices[0])
                    if low <= price <= high:
                        products[sku] = {'SKU':sku,'Price':price,'URL':urljoin(BASE, '/product/'+sku)}
                break
    return list(products.values())

@st.cache_data(ttl=1800, show_spinner=False)
def product_detail(sku):
    url = BASE + '/product/' + sku
    r = requests.get(url, headers=HEADERS, timeout=25)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, 'html.parser')
    text = soup.get_text(' ', strip=True)
    h = soup.find('h1')
    title = h.get_text(' ', strip=True) if h else (soup.title.get_text(' ', strip=True) if soup.title else sku)
    match = re.search(r'([0-5](?:\.\d+)?)\s+from\s+([\d,]+)\s+ratings?', text, re.I)
    price_match = re.search(r'\$\s*(\d+\.\d{2})', text)
    type_match = re.search(r'Type:\s*(Red Wine[^\n]*?)(?=\s+Region:|\s+Sub-region:|\s+Alcohol:)', text, re.I)
    return {'SKU':sku,'Wine':title,'Rating':float(match.group(1)) if match else None,
            'Ratings':int(match.group(2).replace(',','')) if match else 0,
            'Detail price':float(price_match.group(1)) if price_match else None,
            'Type':type_match.group(1) if type_match else 'Red Wine', 'URL':url}

def inventory_check(page, sku):
    """Best-effort UI inspection. Unknown is NEVER counted as in stock."""
    try:
        page.goto(BASE+'/product/'+sku, wait_until='domcontentloaded', timeout=25000)
        page.wait_for_timeout(900)
        for label in ['Where to Buy','Find in Store','Check Store Availability']:
            try:
                button = page.get_by_text(label, exact=False).first
                if button.is_visible(timeout=1200):
                    button.click(timeout=2500)
                    page.wait_for_timeout(1100)
                    break
            except Exception:
                continue
        # Some store finders have a location search field.
        for locator in [page.get_by_placeholder(re.compile('city|postal|store|location',re.I)).first,
                        page.locator('input[type="search"]').first]:
            try:
                if locator.is_visible(timeout=600):
                    locator.fill('Tsawwassen', timeout=1200)
                    locator.press('Enter', timeout=1200)
                    page.wait_for_timeout(1300)
                    break
            except Exception:
                continue
        body = page.locator('body').inner_text(timeout=5000)
        lines = [re.sub(r'\s+',' ',s).strip() for s in body.splitlines() if s.strip()]
        hits = [i for i,s in enumerate(lines) if re.search(r'\bTSAWWASSEN\b',s,re.I)]
        for i in hits:
            nearby = ' '.join(lines[max(0,i-2):min(len(lines),i+7)])
            if re.search(r'\b(out of stock|unavailable|0 in stock|sold out)\b',nearby,re.I):
                return 'Out of stock'
            if re.search(r'\b(in stock|available|\d+\s*(?:bottles?|units?|in stock))\b',nearby,re.I):
                return 'In stock'
        return 'Unverified'
    except Exception:
        return 'Unverified'

st.set_page_config(page_title='Tsawwassen Red Wine Finder', layout='wide')
st.title('🍷 Tsawwassen Red Wine Finder')
st.caption('BCLIQUOR customer ratings and prices. Store #98: Tsawwassen, 1319h 56 St, Delta.')
with st.sidebar:
    st.header('Filters')
    band = st.multiselect('Price bands (CAD)', ['Up to $20', '$20.01 to $30'], default=['Up to $20','$20.01 to $30'])
    minimum = st.number_input('More than this many ratings', min_value=0,max_value=100000,value=40,step=10)
    min_stars = st.slider('Minimum average rating',0.0,5.0,0.0,0.1)
    pages = st.number_input('Catalogue pages to scan (25 wines/page)',1,100,30)
    check_stock = st.checkbox('Check Tsawwassen inventory with browser automation',value=True)
    st.caption('Inventory checking uses Playwright and may be unverified if the website changes. Unverified never means in stock.')
run = st.button('Find wines',type='primary')
if run:
    if not band:
        st.warning('Choose at least one price band.')
        st.stop()
    low = 0 if 'Up to $20' in band else 20.01
    high = 30 if '$20.01 to $30' in band else 20
    items = {}
    progress = st.progress(0,text='Reading catalogue')
    for page_no in range(1,int(pages)+1):
        try:
            found = catalog_page(page_no,low,high)
            if not found: break
            for item in found: items[item['SKU']] = item
        except Exception as e:
            st.warning(f'Catalogue page {page_no} could not be read: {e}')
            break
        progress.progress(page_no/int(pages),text=f'Catalogue page {page_no}/{pages}')
        time.sleep(0.15)
    if not items:
        st.error('No products could be extracted. The website layout or access restrictions may have changed.')
        st.stop()
    progress.progress(0,text='Reading individual product ratings')
    details = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(product_detail,sku):sku for sku in items}
        for idx,f in enumerate(as_completed(futures),1):
            try:
                d = f.result()
                d['Price'] = items[d['SKU']]['Price']
                if d['Ratings'] > minimum and d['Rating'] is not None and d['Rating'] >= min_stars:
                    details.append(d)
            except Exception: pass
            progress.progress(idx/len(futures),text=f'Checked ratings: {idx}/{len(futures)}')
    if check_stock and details:
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                tab = browser.new_page()
                for idx,d in enumerate(details,1):
                    d['Tsawwassen stock'] = inventory_check(tab,d['SKU'])
                    progress.progress(idx/len(details),text=f'Checking Tsawwassen: {idx}/{len(details)}')
                    time.sleep(0.2)
                browser.close()
        except Exception as e:
            st.warning(f'Browser inventory check unavailable: {e}')
            for d in details: d['Tsawwassen stock'] = 'Unverified'
    else:
        for d in details: d['Tsawwassen stock'] = 'Unverified'
    progress.empty()
    df = pd.DataFrame(details)
    if df.empty:
        st.info('No wines meet the rating threshold in the scanned pages.')
    else:
        df['Price band'] = df['Price'].apply(lambda x:'Up to $20' if x<=20 else '$20.01 to $30')
        df = df[df['Price band'].isin(band)].sort_values(['Rating','Ratings'],ascending=[False,False])
        stock_only = st.checkbox('Show only confirmed in stock at Tsawwassen',value=True)
        view = df[df['Tsawwassen stock']=='In stock'] if stock_only else df
        st.write(f'{len(view)} wines displayed; {len(df)} meet the price and ratings criteria.')
        if stock_only and view.empty:
            st.warning('No inventory confirmations obtained. Uncheck the stock-only filter to see rated wines with unverified availability. This is not evidence that Tsawwassen has no stock.')
        st.dataframe(view[['Wine','Price band','Price','Rating','Ratings','Tsawwassen stock','SKU','URL']],hide_index=True,use_container_width=True,
                     column_config={'URL':st.column_config.LinkColumn('BCLIQUOR product')})
        st.download_button('Download displayed list as CSV',view.to_csv(index=False).encode('utf-8'),'tsawwassen_red_wines.csv','text/csv')
st.caption('Prices exclude tax/deposit. Check availability with the store before travelling. This is an independent personal tool, not affiliated with BCLIQUOR.')
