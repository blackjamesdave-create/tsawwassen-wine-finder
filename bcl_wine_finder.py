"""Tsawwassen wine finder: compact, scrollable table using public JSON data."""
import math
import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse
import requests
import pandas as pd
import streamlit as st

BASE = 'https://www.bcliquorstores.com'
BROWSE = BASE + '/ajax/browse'
INVENTORY = BASE + '/ajax/get-product-inventory'
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36',
    'Accept': 'application/json, text/javascript, */*; q=0.01',
    'Referer': BASE + '/product-catalogue?category=wine&type=red%20wine',
}

st.set_page_config(page_title='Tsawwassen Red Wine Finder', page_icon='🍷', layout='wide')
st.title('🍷 Tsawwassen Red Wine Finder')
st.caption('BCLIQUOR red wines | Tsawwassen Store #98 | Prices in CAD')


def get_json(url, params):
    response = requests.get(url, params=params, headers=HEADERS, timeout=25)
    response.raise_for_status()
    return response.json()


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_catalogue():
    size = 24
    params = {'type': 'red wine', 'category': 'wine', 'sort': 'name.raw:asc', 'size': size}
    first = get_json(BROWSE, {**params, 'page': 1})
    total = int(first.get('hits', {}).get('total', 0))
    hits = first.get('hits', {}).get('hits', [])
    if total <= 0 or not hits:
        raise RuntimeError('No catalogue products returned.')
    page_count = math.ceil(total / size)
    if page_count > 150:
        raise RuntimeError('Unexpected catalogue size; stopping for safety.')
    if page_count > 1:
        with ThreadPoolExecutor(max_workers=6) as pool:
            jobs = {pool.submit(get_json, BROWSE, {**params, 'page': page}): page
                    for page in range(2, page_count + 1)}
            batches = {}
            for job in as_completed(jobs):
                batches[jobs[job]] = job.result().get('hits', {}).get('hits', [])
        for page in range(2, page_count + 1):
            hits.extend(batches[page])
    products = {}
    for hit in hits:
        item = hit.get('_source') or {}
        sku = str(item.get('sku') or hit.get('_id') or '')
        if sku and item.get('productType') == 'Red Wine':
            products[sku] = item
    if len(products) < total * 0.90:
        raise RuntimeError(f'Only {len(products)} unique products retrieved out of {total}; '
                           'catalogue pagination may have changed.')
    return list(products.values()), total


@st.cache_data(ttl=300, show_spinner=False)
def fetch_stock(sku):
    try:
        entries = get_json(INVENTORY, {'sku': sku})
        if not isinstance(entries, list):
            return None, 'Unverified (unexpected response)'
        for entry in entries:
            if str(entry.get('storeNumber')) == '98':
                amount = (entry.get('inventory') or {}).get('available')
                if amount is None:
                    return None, 'Unverified (quantity missing)'
                count = int(amount)
                return count, 'In stock' if count > 0 else 'Out of stock'
        return None, 'Unverified (store not listed)'
    except Exception as exc:
        return None, f'Unverified ({type(exc).__name__})'


@st.cache_data(ttl=86400, show_spinner=False)
def bottle_photo(url):
    """Return a browser-renderable data URI, or original HTTPS URL as fallback."""
    if not url:
        return None
    url = str(url).replace('http://', 'https://', 1)
    parsed = urlparse(url)
    if parsed.scheme != 'https' or parsed.hostname not in ('www.bcliquorstores.com', 'bcliquorstores.com'):
        return None
    # Catalogue sometimes supplies .jpeg, while actual product photos use .jpg.
    # Try the verified .jpg path first; retain original URL as fallback.
    corrected = url[:-5] + '.jpg' if url.lower().endswith('.jpeg') else url
    candidates = list(dict.fromkeys((corrected, url)))
    for candidate in candidates:
        try:
            response = requests.get(candidate, headers={**HEADERS, 'Accept': 'image/avif,image/webp,image/jpeg,image/png,image/*'}, timeout=8)
            response.raise_for_status()
            content_type = response.headers.get('Content-Type', '').split(';')[0].lower()
            if content_type not in ('image/jpeg', 'image/png', 'image/webp', 'image/gif'):
                continue
            if not (100 < len(response.content) < 3_000_000):
                continue
            encoded = base64.b64encode(response.content).decode('ascii')
            return f'data:{content_type};base64,{encoded}'
        except requests.RequestException:
            continue
    # Browser may be able to load the public HTTPS image even if the server cannot.
    return None


def number(value):
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


PRICE_BANDS = [
    ('Up to $10', 0, 10),
    ('$10.01 to $15', 10, 15),
    ('$15.01 to $20', 15, 20),
    ('$20.01 to $25', 20, 25),
    ('$25.01 to $30', 25, 30),
    ('$30.01 to $40', 30, 40),
    ('$40.01 to $50', 40, 50),
    ('$50.01 to $75', 50, 75),
    ('$75.01 to $100', 75, 100),
    ('Over $100', 100, float('inf')),
]
PRICE_LABELS = [name for name, _, _ in PRICE_BANDS]


def price_band(price):
    for name, low, high in PRICE_BANDS:
        if low <= price <= high if low == 0 else low < price <= high:
            return name
    return None


with st.sidebar:
    st.header('Your filters')
    bands = st.multiselect('Price bands (CAD)', PRICE_LABELS,
                           default=PRICE_LABELS[:5])
    min_votes = st.number_input('More than this many customer ratings', 0, 100000, 40, step=10)
    min_rating = st.slider('Minimum average customer rating', 0.0, 5.0, 3.7, 0.1)
    min_stock = st.number_input('Minimum bottles at Tsawwassen', 1, 1000, 1)
    confirmed_only = st.checkbox('Only show confirmed Tsawwassen stock', value=True)
    st.caption('Catalogue cached for 30 minutes; stock for 5 minutes.')
    if st.button('Clear data cache'):
        fetch_catalogue.clear()
        fetch_stock.clear()
        bottle_photo.clear()
        st.success('Cache cleared. Click Find wines to refresh.')

if st.button('Find wines', type='primary'):
    if not bands:
        st.warning('Choose at least one price band.')
    else:
        try:
            with st.spinner('Retrieving red wine catalogue...'):
                products, total = fetch_catalogue()
            matches = []
            for item in products:
                price, rating = number(item.get('currentPrice')), number(item.get('consumerRating'))
                try:
                    votes = int(item.get('votes') or 0)
                except (TypeError, ValueError):
                    votes = 0
                if price is None or rating is None or votes <= min_votes or rating < min_rating:
                    continue
                band = price_band(price)
                if band not in bands:
                    continue
                sku = str(item.get('sku') or '')
                variety = item.get('redVarietal') or item.get('grapeType') or 'Unspecified'
                region = item.get('region') or (item.get('subCategory') or {}).get('description') or 'Unspecified'
                subregion = item.get('subRegion')
                if subregion and str(subregion).strip().lower() not in ('other', 'none', 'null'):
                    region = f'{region} / {subregion}'
                sweetness_code = str(item.get('sweetness') or '').zfill(2)
                sweetness = '00 - Dry' if sweetness_code == '00' else (sweetness_code or 'Unspecified')
                matches.append({'Wine': item.get('name') or sku, 'SKU': sku,
                                'Type': f'Red Wine - {variety}', 'Region': region, 'Sweetness': sweetness,
                                'Price': price, 'Price band': band,
                                'Rating': round(rating, 1), 'Number of ratings': votes,
                                'Photo': str(item.get('image') or '').replace('http://', 'https://', 1),
                                'Tsawwassen bottles': None, 'Stock status': 'Unverified',
                                'Product link': BASE + '/product/' + sku})
            if matches:
                progress = st.progress(0, 'Checking Store #98 inventory')
                with ThreadPoolExecutor(max_workers=8) as pool:
                    jobs = {pool.submit(fetch_stock, row['SKU']): row for row in matches}
                    for index, job in enumerate(as_completed(jobs), 1):
                        row = jobs[job]
                        try:
                            row['Tsawwassen bottles'], row['Stock status'] = job.result()
                        except Exception as exc:
                            row['Stock status'] = f'Unverified ({type(exc).__name__})'
                        progress.progress(index / len(jobs), f'Inventory {index}/{len(jobs)}')
                progress.empty()
            st.session_state['wine_data'] = pd.DataFrame(matches)
            st.session_state['catalogue_count'] = len(products)
            st.session_state['catalogue_total'] = total
            st.session_state['last_filters'] = (tuple(bands), min_votes, min_rating)
        except Exception as exc:
            st.error(f'Search failed: {exc}')

if 'wine_data' in st.session_state:
    df = st.session_state['wine_data'].copy()
    if df.empty:
        st.info('No wines meet the price and ratings thresholds.')
    else:
        stock_ok = df['Tsawwassen bottles'].apply(lambda x: x is not None and x >= min_stock)
        shown = df[stock_ok].copy() if confirmed_only else df.copy()
        shown = shown.sort_values(['Rating', 'Number of ratings'], ascending=[False, False])
        st.success(f"Scanned {st.session_state['catalogue_count']:,} red wines. "
                   f'{len(df)} meet price/rating filters; {int(stock_ok.sum())} have confirmed '
                   f'Tsawwassen stock of at least {min_stock} bottle(s).')
        st.caption('Results below use the filters from your last Find wines search. '
                   'After changing price or rating thresholds, click Find wines again.')
        if shown.empty:
            st.warning('No confirmed matches. Uncheck the stock-only filter to inspect unverified wines.')
        else:
            st.download_button('⬇ Download displayed wines (CSV)', shown.to_csv(index=False).encode('utf-8'),
                               'tsawwassen_red_wines.csv', 'text/csv')
            group_options = ['All selected price bands'] + [b for b in PRICE_LABELS
                                                              if b in shown['Price band'].values]
            group = st.selectbox('Browse by price', group_options)
            if group != 'All selected price bands':
                shown = shown[shown['Price band'] == group]
            st.caption(f'Showing {len(shown)} matching wines, sorted by highest rating. Scroll inside the table to browse.')
            # Fetch thumbnails concurrently, while preserving original row order.
            image_urls = shown['Photo'].fillna('').tolist()
            unique_urls = list(dict.fromkeys(u for u in image_urls if u))
            image_map = {}
            with st.spinner('Preparing bottle thumbnails...'):
                with ThreadPoolExecutor(max_workers=12) as pool:
                    futures = {pool.submit(bottle_photo, url): url for url in unique_urls}
                    for future in as_completed(futures):
                        url = futures[future]
                        try:
                            image_map[url] = future.result()
                        except Exception:
                            image_map[url] = None
            table = shown.copy()
            table['Photo'] = table['Photo'].map(image_map)
            table['Tsawwassen bottles'] = pd.to_numeric(table['Tsawwassen bottles'], errors='coerce')
            st.dataframe(
                table[['Photo', 'Wine', 'Type', 'Region', 'Sweetness', 'Price band', 'Price', 'Rating', 'Number of ratings',
                       'Tsawwassen bottles', 'Stock status', 'Product link']],
                hide_index=True, use_container_width=True, height=750,
                column_config={
                    'Photo': st.column_config.ImageColumn('Bottle', width='small'),
                    'Wine': st.column_config.TextColumn('Wine', width='large'),
                    'Type': st.column_config.TextColumn('Type', width='medium'),
                    'Region': st.column_config.TextColumn('Region', width='medium'),
                    'Sweetness': st.column_config.TextColumn('Sweetness', width='small'),
                    'Price band': st.column_config.TextColumn('Price band', width='small'),
                    'Price': st.column_config.NumberColumn('Price (CAD)', format='$%.2f'),
                    'Rating': st.column_config.NumberColumn('Rating', format='%.1f'),
                    'Number of ratings': st.column_config.NumberColumn('Ratings', format='%d'),
                    'Tsawwassen bottles': st.column_config.NumberColumn('Tsawwassen stock', format='%.0f'),
                    'Stock status': st.column_config.TextColumn('Stock status'),
                    'Product link': st.column_config.LinkColumn('BCLIQUOR link', display_text='View wine'),
                },
            )
            missing = sum(not image_map.get(url) for url in image_urls)
            if missing:
                st.caption(f'{missing} bottle image(s) could not be retrieved from BCLIQUOR. '
                           'Product links and other wine details remain available.')

st.caption('Independent personal tool, not affiliated with BCLIQUOR. '
           'Stock may change; confirm with the store before travelling. Prices exclude taxes/deposits.')
