"""Tsawwassen wine finder: fast public JSON lookup with paginated visual cards."""
import math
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


@st.cache_data(ttl=3600, show_spinner=False)
def bottle_photo(url):
    """Fetch image bytes server-side: avoids browser hotlink / mixed-content failures."""
    if not url:
        return None
    url = str(url).replace('http://', 'https://', 1)
    parsed = urlparse(url)
    if parsed.scheme != 'https' or parsed.hostname not in ('www.bcliquorstores.com', 'bcliquorstores.com'):
        return None
    try:
        response = requests.get(url, headers=HEADERS, timeout=12)
        response.raise_for_status()
        if not response.headers.get('Content-Type', '').lower().startswith('image/'):
            return None
        if len(response.content) > 3_000_000:
            return None
        return response.content
    except requests.RequestException:
        return None


def number(value):
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


with st.sidebar:
    st.header('Your filters')
    bands = st.multiselect('Price bands (CAD)', ['Up to $20', '$20.01 to $30'],
                           default=['Up to $20', '$20.01 to $30'])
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
                band = 'Up to $20' if price <= 20 else '$20.01 to $30' if price <= 30 else None
                if band not in bands:
                    continue
                sku = str(item.get('sku') or '')
                matches.append({'Wine': item.get('name') or sku, 'SKU': sku,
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
            group_options = ['Both price bands'] + [b for b in ['Up to $20', '$20.01 to $30']
                                                       if b in shown['Price band'].values]
            group = st.radio('Browse by price', group_options, horizontal=True)
            if group != 'Both price bands':
                shown = shown[shown['Price band'] == group]
            st.caption(f'Showing all {len(shown)} matching wines, sorted by highest rating. Scroll down to browse.')
            visible = shown
            for row in visible.to_dict('records'):
                with st.container(border=True):
                    image_col, info_col = st.columns([1, 4], gap='medium')
                    with image_col:
                        photo = bottle_photo(row['Photo'])
                        if photo:
                            st.image(photo, width=110)
                        else:
                            st.caption('Photo unavailable')
                    with info_col:
                        st.markdown(f"**{row['Wine']}**")
                        st.markdown(f"**${row['Price']:.2f}** · ⭐ {row['Rating']:.1f}/5 "
                                    f"({row['Number of ratings']} ratings)")
                        qty = row['Tsawwassen bottles']
                        if qty is not None:
                            st.markdown(f"**{qty} bottles at Tsawwassen** · {row['Stock status']}")
                        else:
                            st.markdown(f"**{row['Stock status']}**")
                        st.markdown(f"[View on BCLIQUOR]({row['Product link']}) · SKU {row['SKU']}")
            with st.expander('View all matching wines as a table'):
                st.dataframe(shown[['Wine', 'Price band', 'Price', 'Rating', 'Number of ratings',
                                    'Tsawwassen bottles', 'Stock status', 'Product link']],
                             hide_index=True, use_container_width=True)

st.caption('Independent personal tool, not affiliated with BCLIQUOR. '
           'Stock may change; confirm with the store before travelling. Prices exclude taxes/deposits.')
