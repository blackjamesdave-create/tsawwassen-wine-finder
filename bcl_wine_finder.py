"""Tsawwassen wine finder: fast catalogue and inventory, compact filterable table."""
import base64
import math
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse

import pandas as pd
import requests
import streamlit as st

BASE = 'https://www.bcliquorstores.com'
HEADERS = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36', 'Accept': '*/*', 'Referer': BASE + '/product-catalogue?category=wine&type=red%20wine'}
BANDS = [('Up to $10', 0, 10), ('$10.01 to $15', 10, 15), ('$15.01 to $20', 15, 20), ('$20.01 to $25', 20, 25), ('$25.01 to $30', 25, 30), ('$30.01 to $40', 30, 40), ('$40.01 to $50', 40, 50), ('$50.01 to $75', 50, 75), ('$75.01 to $100', 75, 100), ('Over $100', 100, float('inf'))]
LABELS = [x[0] for x in BANDS]

st.set_page_config(page_title='Tsawwassen Red Wine Finder', page_icon='🍷', layout='wide')
st.title('🍷 Tsawwassen Red Wine Finder')
st.caption('BCLIQUOR red wines | Tsawwassen Store #98 | Prices in CAD')

def get_json(path, params):
    r = requests.get(BASE + path, params=params, headers=HEADERS, timeout=25)
    r.raise_for_status()
    return r.json()

@st.cache_data(ttl=1800, show_spinner=False)
def catalogue():
    params = {'type': 'red wine', 'category': 'wine', 'sort': 'name.raw:asc', 'size': 24}
    first = get_json('/ajax/browse', {**params, 'page': 1})
    total = int(first.get('hits', {}).get('total', 0))
    hits = list(first.get('hits', {}).get('hits', []))
    if not hits or total <= 0:
        raise ValueError('BCLIQUOR catalogue returned no products')
    pages = math.ceil(total / 24)
    if pages > 150:
        raise ValueError('Unexpected catalogue size')
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(get_json, '/ajax/browse', {**params, 'page': p}): p for p in range(2, pages + 1)}
        batches = {futures[f]: f.result().get('hits', {}).get('hits', []) for f in as_completed(futures)}
    for p in range(2, pages + 1):
        hits.extend(batches[p])
    unique = {}
    for hit in hits:
        item = hit.get('_source') or {}
        sku = str(item.get('sku') or hit.get('_id') or '')
        if sku and item.get('productType') == 'Red Wine':
            unique[sku] = item
    if len(unique) < total * 0.90:
        raise ValueError(f'Incomplete catalogue: {len(unique)} of {total} products')
    return list(unique.values())

@st.cache_data(ttl=300, show_spinner=False)
def stock(sku):
    try:
        records = get_json('/ajax/get-product-inventory', {'sku': sku})
        if not isinstance(records, list):
            return None, 'Unverified'
        for entry in records:
            if str(entry.get('storeNumber')) == '98':
                qty = (entry.get('inventory') or {}).get('available')
                if qty is None:
                    return None, 'Unverified'
                qty = int(qty)
                return qty, 'In stock' if qty > 0 else 'Out of stock'
        return None, 'Unverified'
    except Exception:
        return None, 'Unverified'

@st.cache_data(ttl=86400, show_spinner=False)
def photo(url):
    if not url:
        return None
    url = str(url).replace('http://', 'https://', 1)
    parsed = urlparse(url)
    if parsed.hostname not in ('www.bcliquorstores.com', 'bcliquorstores.com'):
        return None
    options = [url[:-5] + '.jpg', url] if url.lower().endswith('.jpeg') else [url]
    for candidate in options:
        try:
            r = requests.get(candidate, headers=HEADERS, timeout=8)
            r.raise_for_status()
            mime = r.headers.get('Content-Type', '').split(';')[0].lower()
            if mime in ('image/jpeg', 'image/png', 'image/webp') and 100 < len(r.content) < 3_000_000:
                return 'data:' + mime + ';base64,' + base64.b64encode(r.content).decode('ascii')
        except requests.RequestException:
            pass
    return None

def price_band(price):
    for name, low, high in BANDS:
        if (low <= price <= high) if low == 0 else (low < price <= high):
            return name
    return None

with st.sidebar:
    st.header('Your filters')
    selected_bands = st.multiselect('Price bands (CAD)', LABELS, default=LABELS[:5])
    min_votes = st.number_input('More than this many customer ratings', 0, 100000, 40, step=10)
    min_rating = st.slider('Minimum average customer rating', 0., 5., 3.7, .1)
    min_bottles = st.number_input('Minimum bottles at Tsawwassen', 1, 1000, 1)
    confirmed_only = st.checkbox('Only show confirmed Tsawwassen stock', value=True)
    if st.button('Clear data cache'):
        catalogue.clear(); stock.clear(); photo.clear()
        st.info('Cache cleared. Click Find wines to refresh.')

if st.button('Find wines', type='primary'):
    if not selected_bands:
        st.warning('Select at least one price band.')
    else:
        try:
            with st.spinner('Retrieving BCLIQUOR catalogue...'):
                products = catalogue()
            matches = []
            for item in products:
                try:
                    price = float(item.get('currentPrice'))
                    rating = float(item.get('consumerRating'))
                    votes = int(item.get('votes') or 0)
                except (ValueError, TypeError):
                    continue
                band = price_band(price)
                if band not in selected_bands or rating < min_rating or votes <= min_votes:
                    continue
                sku = str(item.get('sku') or '')
                region = item.get('region') or (item.get('subCategory') or {}).get('description') or 'Unspecified'
                sub = item.get('subRegion')
                if sub and str(sub).lower() not in ('other', 'none'):
                    region += ' / ' + str(sub)
                sweetness = str(item.get('sweetness') or '').zfill(2)
                matches.append({'Bottle': str(item.get('image') or ''), 'Wine': item.get('name') or sku,
                                'Type': 'Red Wine - ' + str(item.get('redVarietal') or item.get('grapeType') or 'Other'),
                                'Region': region, 'Sweetness': '00 - Dry' if sweetness == '00' else sweetness,
                                'Price band': band, 'Price': price, 'Rating': round(rating, 1),
                                'Ratings': votes, 'Stock': None, 'Status': 'Unverified',
                                'Link': BASE + '/product/' + sku, 'SKU': sku})
            if matches:
                progress = st.progress(0, 'Checking Tsawwassen inventory')
                with ThreadPoolExecutor(max_workers=8) as pool:
                    jobs = {pool.submit(stock, row['SKU']): row for row in matches}
                    for i, future in enumerate(as_completed(jobs), 1):
                        row = jobs[future]
                        row['Stock'], row['Status'] = future.result()
                        progress.progress(i / len(jobs), f'Inventory {i}/{len(jobs)}')
                progress.empty()
            st.session_state['wines'] = pd.DataFrame(matches)
            st.session_state['scanned'] = len(products)
            st.session_state['search_bands'] = tuple(selected_bands)
            st.session_state['search_votes'] = min_votes
            st.session_state['search_rating'] = min_rating
        except Exception as e:
            st.error(f'Search failed: {e}')

if 'wines' in st.session_state:
    df = st.session_state['wines']
    if df.empty:
        st.info('No wines meet those criteria.')
    else:
        in_stock = df['Stock'].apply(lambda x: x is not None and x >= min_bottles)
        results = df[in_stock].copy() if confirmed_only else df.copy()
        results = results.sort_values(['Rating', 'Ratings'], ascending=False)
        st.success(f"Scanned {st.session_state['scanned']:,} red wines. {len(df)} meet price/rating filters; {int(in_stock.sum())} have confirmed Tsawwassen stock.")
        st.caption('Changing price or rating thresholds requires clicking Find wines again. Stock-only and display-band selections update immediately.')
        available_bands = [b for b in LABELS if b in set(results['Price band'])]
        display_bands = st.multiselect('Show these price bands in the results', available_bands,
                                      default=available_bands, key='display_bands')
        results = results[results['Price band'].isin(display_bands)]
        # Streamlit's dataframe headers sort but do not provide Excel-style
        # dropdown filtering. Place compact, immediately applied filters above it.
        type_options = sorted(results['Type'].dropna().unique().tolist())
        region_options = sorted(results['Region'].dropna().unique().tolist())
        type_col, region_col = st.columns(2)
        with type_col:
            with st.popover('Type ▾', use_container_width=True):
                selected_types = st.multiselect(
                    'Show only these wine types', type_options,
                    default=[], placeholder='All types', key='table_type_filter')
        with region_col:
            with st.popover('Region ▾', use_container_width=True):
                selected_regions = st.multiselect(
                    'Show only these regions', region_options,
                    default=[], placeholder='All regions', key='table_region_filter')
        if selected_types:
            results = results[results['Type'].isin(selected_types)]
        if selected_regions:
            results = results[results['Region'].isin(selected_regions)]
        st.caption('Type and Region filters apply immediately. Leave a selection empty to show all. '
                   f'{len(results)} wines displayed; click column headings to sort.')
        st.download_button('⬇ Download displayed wines (CSV)', results.to_csv(index=False).encode('utf-8'),
                           'tsawwassen_red_wines.csv', 'text/csv')
        if not results.empty:
            urls = list(dict.fromkeys(results['Bottle'].fillna('').tolist()))
            with st.spinner('Preparing bottle thumbnails...'):
                with ThreadPoolExecutor(max_workers=12) as pool:
                    jobs = {pool.submit(photo, u): u for u in urls if u}
                    images = {}
                    for future in as_completed(jobs):
                        images[jobs[future]] = future.result()
            table = results.copy()
            table['Bottle'] = table['Bottle'].map(images)
            table['Stock'] = pd.to_numeric(table['Stock'], errors='coerce')
            # Compact default view keeps the product link visible on typical desktop screens.
            columns = ['Bottle', 'Wine', 'Type', 'Region', 'Price band', 'Price', 'Rating', 'Ratings', 'Stock', 'Link']
            st.dataframe(table[columns], hide_index=True, use_container_width=True, height=720,
                         column_config={
                             'Bottle': st.column_config.ImageColumn('Bottle', width=52),
                             'Wine': st.column_config.TextColumn('Wine', width='medium'),
                             'Type': st.column_config.TextColumn('Type', width='small'),
                             'Region': st.column_config.TextColumn('Region', width='small'),
                             'Price band': st.column_config.TextColumn('Band', width='small'),
                             'Price': st.column_config.NumberColumn('Price', format='$%.2f', width=76),
                             'Rating': st.column_config.NumberColumn('Stars', format='%.1f', width=62),
                             'Ratings': st.column_config.NumberColumn('# Reviews', format='%d', width=84),
                             'Stock': st.column_config.NumberColumn('Stock #98', format='%.0f', width=83),
                             'Link': st.column_config.LinkColumn('Product', display_text='View', width=76),
                         })
            with st.expander('Inventory verification details'):
                st.dataframe(results[['Wine', 'SKU', 'Stock', 'Status']], hide_index=True)

st.caption('Independent tool, not affiliated with BCLIQUOR. Inventory can change; confirm with the store before travelling. Prices exclude taxes and deposits.')
