"""Independent BCLIQUOR red wine finder using the website's public JSON responses."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import math
import requests
import pandas as pd
import streamlit as st

BASE = 'https://www.bcliquorstores.com'
BROWSE = BASE + '/ajax/browse'
INVENTORY = BASE + '/ajax/get-product-inventory'
STORE = '98'
HEADERS = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36',
           'Accept': 'application/json, text/javascript, */*; q=0.01',
           'Referer': BASE + '/product-catalogue?category=wine&type=red%20wine'}

st.set_page_config(page_title='Tsawwassen Red Wine Finder', layout='wide')
st.title('🍷 Tsawwassen Red Wine Finder')
st.caption('BCLIQUOR red wines | Store #98, Tsawwassen | Live website data')


def request_json(url, params):
    response = requests.get(url, params=params, headers=HEADERS, timeout=22)
    response.raise_for_status()
    return response.json()


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_catalogue():
    """Retrieve all pages of red wine products; fail rather than return a partial catalogue."""
    page_size = 24  # Known working value from BCLIQUOR's own request.
    base_params = {'type': 'red wine', 'category': 'wine', 'sort': 'name.raw:asc', 'size': page_size}
    first = request_json(BROWSE, {**base_params, 'page': 1})
    total = int(first.get('hits', {}).get('total', 0))
    first_hits = first.get('hits', {}).get('hits', [])
    if not total or not first_hits:
        raise RuntimeError('Catalogue returned no product hits. The API format may have changed.')
    # If the site uses a different paging convention, repeated SKUs will be caught below.
    pages = math.ceil(total / page_size)
    if pages > 150:
        raise RuntimeError(f'Unexpectedly large page count: {pages}. Stopping for safety.')
    all_hits = list(first_hits)
    if pages > 1:
        with ThreadPoolExecutor(max_workers=6) as pool:
            jobs = {pool.submit(request_json, BROWSE, {**base_params, 'page': i}): i
                    for i in range(2, pages + 1)}
            page_results = {}
            for future in as_completed(jobs):
                i = jobs[future]
                page_results[i] = future.result().get('hits', {}).get('hits', [])
        for i in range(2, pages + 1):
            all_hits.extend(page_results[i])
    products = {}
    for hit in all_hits:
        source = hit.get('_source') or {}
        sku = str(source.get('sku') or hit.get('_id') or '')
        if sku and source.get('productType') == 'Red Wine':
            products[sku] = source
    if len(products) < total * 0.90:
        raise RuntimeError(f'Catalogue incomplete: {len(products)} unique red wines out of {total} expected. '
                           'Pagination or server response may have changed; please try again later.')
    return list(products.values()), total


@st.cache_data(ttl=300, show_spinner=False)
def fetch_stock(sku):
    """Return (quantity, status); missing store row is not interpreted as zero stock."""
    try:
        records = request_json(INVENTORY, {'sku': sku})
        if not isinstance(records, list):
            return None, 'Unverified (unexpected response)'
        for record in records:
            if str(record.get('storeNumber')) == STORE:
                inv = record.get('inventory') or {}
                available = inv.get('available')
                if available is None:
                    return None, 'Unverified (missing quantity)'
                quantity = int(available)
                return quantity, 'In stock' if quantity > 0 else 'Out of stock'
        return None, 'Unverified (Store #98 not listed)'
    except Exception as error:
        return None, f'Unverified ({type(error).__name__})'


def as_float(value):
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


with st.sidebar:
    st.header('Your filters')
    bands = st.multiselect('Price bands (CAD)', ['Up to $20', '$20.01 to $30'],
                           default=['Up to $20', '$20.01 to $30'])
    min_votes = st.number_input('More than this many customer ratings', min_value=0,
                                max_value=100000, value=40, step=10)
    min_stars = st.slider('Minimum average customer rating', 0.0, 5.0, 3.7, 0.1)
    min_bottles = st.number_input('Minimum bottles at Tsawwassen', 1, 1000, 1)
    confirmed_only = st.checkbox('Only show confirmed Tsawwassen stock', value=True)
    st.caption('Catalogue cached for 30 minutes; store quantities cached for 5 minutes. '
               'Click Clear data cache to force a fresh lookup.')
    if st.button('Clear data cache'):
        fetch_catalogue.clear()
        fetch_stock.clear()
        st.success('Cached wine and stock data cleared.')

if st.button('Find wines', type='primary'):
    if not bands:
        st.warning('Choose at least one price band.')
        st.stop()
    try:
        with st.spinner('Retrieving the full BCLIQUOR red wine catalogue...'):
            products, total = fetch_catalogue()
    except Exception as error:
        st.error(f'Could not retrieve a complete catalogue: {error}')
        st.stop()
    candidates = []
    for product in products:
        price = as_float(product.get('currentPrice'))
        rating = as_float(product.get('consumerRating'))
        votes = product.get('votes')
        try:
            votes = int(votes)
        except (ValueError, TypeError):
            votes = 0
        if price is None or rating is None:
            continue
        if not ((price <= 20 and 'Up to $20' in bands) or
                (20 < price <= 30 and '$20.01 to $30' in bands)):
            continue
        if votes <= min_votes or rating < min_stars:
            continue
        sku = str(product.get('sku', ''))
        photo = str(product.get('image') or '').replace('http://', 'https://', 1)
        candidates.append({'Photo': photo, 'Wine': product.get('name', sku),
                           'Price band': 'Up to $20' if price <= 20 else '$20.01 to $30',
                           'Price': price, 'Rating': round(rating, 1), 'Number of ratings': votes,
                           'SKU': sku, 'Tsawwassen bottles': None,
                           'Stock status': 'Unverified', 'Product link': BASE + '/product/' + sku})
    if not candidates:
        st.info(f'No wines meet those price and rating criteria among {len(products)} catalogue items.')
        st.stop()
    bar = st.progress(0, text='Checking Store #98 inventory')
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(fetch_stock, row['SKU']): row for row in candidates}
        for index, future in enumerate(as_completed(futures), 1):
            row = futures[future]
            try:
                row['Tsawwassen bottles'], row['Stock status'] = future.result()
            except Exception as error:
                row['Stock status'] = f'Unverified ({type(error).__name__})'
            bar.progress(index / len(futures), text=f'Checking Tsawwassen inventory {index}/{len(futures)}')
    bar.empty()
    df = pd.DataFrame(candidates)
    stock = df['Tsawwassen bottles'].apply(lambda n: n is not None and n >= min_bottles)
    shown = df[stock].copy() if confirmed_only else df.copy()
    shown = shown.sort_values(['Rating', 'Number of ratings'], ascending=[False, False])
    st.success(f'Checked {len(products):,} red wines (catalogue total: {total:,}). '
               f'{len(df)} meet price/rating filters; {int(stock.sum())} have confirmed '
               f'Tsawwassen stock of at least {min_bottles} bottle(s).')
    if shown.empty:
        st.warning('No confirmed matches to display. Uncheck the confirmed-stock filter '
                   'to see any unverified wines. Missing store data is not proof of zero stock.')
    else:
        st.dataframe(shown[['Photo', 'Wine', 'Price band', 'Price', 'Rating', 'Number of ratings',
                            'Tsawwassen bottles', 'Stock status', 'Product link']],
                     hide_index=True, use_container_width=True,
                     column_config={'Photo': st.column_config.ImageColumn('Bottle photo', width='small'),
                                    'Price': st.column_config.NumberColumn('Price (CAD)', format='$%.2f'),
                                    'Product link': st.column_config.LinkColumn('Product'),
                                    'Tsawwassen bottles': st.column_config.NumberColumn('Bottles', format='%d')})
        st.download_button('Download displayed list (CSV)', shown.to_csv(index=False).encode('utf-8'),
                           'tsawwassen_red_wines.csv', 'text/csv')
    with st.expander('Inventory verification details'):
        st.dataframe(df[['Wine', 'SKU', 'Tsawwassen bottles', 'Stock status']], hide_index=True)
    st.caption('Search completed at ' + datetime.now().strftime('%Y-%m-%d %H:%M') +
               ' server time. Prices exclude taxes/deposits. Call the store to confirm stock before travelling.')

st.caption('Independent personal tool, not affiliated with BCLIQUOR. Public website interfaces may change.')
