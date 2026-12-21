"""Tsawwassen wine finder: fast catalogue and inventory, compact filterable table."""
import base64
import json
import html
import math
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse

import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components

BASE = 'https://www.bcliquorstores.com'
HEADERS = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36', 'Accept': '*/*', 'Referer': BASE + '/product-catalogue?category=wine'}
BANDS = [('Up to $10', 0, 10), ('$10.01 to $15', 10, 15), ('$15.01 to $20', 15, 20), ('$20.01 to $25', 20, 25), ('$25.01 to $30', 25, 30), ('$30.01 to $40', 30, 40), ('$40.01 to $50', 40, 50), ('$50.01 to $75', 50, 75), ('$75.01 to $100', 75, 100), ('Over $100', 100, float('inf'))]
LABELS = [x[0] for x in BANDS]

st.set_page_config(page_title='BC Wine Finder', page_icon='🍷', layout='wide', initial_sidebar_state='collapsed')
st.title('🍷 BC Wine Finder')
st.caption('BCLIQUOR wines | Choose categories and store | Prices in CAD')

def get_json(path, params):
    r = requests.get(BASE + path, params=params, headers=HEADERS, timeout=25)
    r.raise_for_status()
    return r.json()

@st.cache_data(ttl=1800, show_spinner=False)
def catalogue():
    params = {'category': 'wine', 'sort': 'name.raw:asc', 'size': 24}
    first = get_json('/ajax/browse', {**params, 'page': 1})
    total = int(first.get('hits', {}).get('total', 0))
    hits = list(first.get('hits', {}).get('hits', []))
    if not hits or total <= 0:
        raise ValueError('BCLIQUOR catalogue returned no products')
    pages = math.ceil(total / 24)
    if pages > 800:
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
        if sku and (str((item.get('category') or {}).get('description', '')).lower() == 'wine' or 'wine' in str(item.get('productType', '')).lower() or item.get('isBCVQA')):
            unique[sku] = item
    if len(unique) < total * 0.90:
        raise ValueError(f'Incomplete catalogue: {len(unique)} of {total} products')
    return list(unique.values())

@st.cache_data(ttl=300, show_spinner=False)
def stock(sku, store_number):
    try:
        records = get_json('/ajax/get-product-inventory', {'sku': sku})
        if not isinstance(records, list):
            return None, 'Unverified'
        for entry in records:
            if str(entry.get('storeNumber')) == str(store_number):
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

WINE_CATEGORIES = ['Red wine', 'White wine', 'BC VQA', 'Sparkling wine', 'Rosé', 'Port', 'Icewine', 'Bordeaux']


def product_categories(item):
    """Classify using catalogue fields; categories may overlap."""
    product_type = str(item.get('productType') or '').lower()
    name = str(item.get('name') or '').lower()
    varietal = str(item.get('redVarietal') or item.get('whiteVarietal') or '').lower()
    region = str(item.get('region') or '').lower()
    subregion = str(item.get('subRegion') or '').lower()
    class_name = str((item.get('class') or {}).get('description') or '').lower()
    combined = ' '.join([product_type, class_name, name, varietal])
    result = set()
    if 'red wine' in product_type or 'red wine' in class_name:
        result.add('Red wine')
    if 'white wine' in product_type or 'white wine' in class_name:
        result.add('White wine')
    if item.get('isBCVQA') is True or 'bc vqa' in [str(c).lower() for c in (item.get('certificates') or [])]:
        result.add('BC VQA')
    if 'sparkling' in combined or 'champagne' in combined or 'prosecco' in combined or 'cava' in combined:
        result.add('Sparkling wine')
    if 'rosé' in combined or 'rose wine' in combined or 'rosé wine' in combined or product_type in ('rose', 'rosé'):
        result.add('Rosé')
    if 'port wine' in combined or 'port -' in combined or product_type == 'port' or 'port wine' in class_name or class_name.endswith(' port'):
        result.add('Port')
    if 'icewine' in combined or 'ice wine' in combined:
        result.add('Icewine')
    if 'bordeaux' in region or 'bordeaux' in subregion or 'bordeaux' in class_name or 'bordeaux' in name:
        result.add('Bordeaux')
    return result


st.subheader('Wine categories')
for i, category in enumerate(WINE_CATEGORIES):
    key = f'wine_category_{i}'
    if key not in st.session_state:
        st.session_state[key] = (category == 'Red wine')
cat_all, cat_clear, _ = st.columns([1, 1, 4])
with cat_all:
    if st.button('Select all categories', use_container_width=True):
        for i in range(len(WINE_CATEGORIES)):
            st.session_state[f'wine_category_{i}'] = True
with cat_clear:
    if st.button('Clear categories', use_container_width=True):
        for i in range(len(WINE_CATEGORIES)):
            st.session_state[f'wine_category_{i}'] = False
category_cols = st.columns(4)
selected_categories = []
for i, category in enumerate(WINE_CATEGORIES):
    with category_cols[i % 4]:
        if st.checkbox(category, key=f'wine_category_{i}'):
            selected_categories.append(category)
st.caption('Categories can overlap. BC VQA and Bordeaux are also classifications of other wine types.')

st.subheader('Find wines')
store_left, store_right = st.columns([1, 3])
with store_left:
    store_number = st.number_input('BCLIQUOR store number', min_value=1, max_value=999, value=98, step=1,
                                   help='Default is Tsawwassen (#98). Find other store numbers using the BCLIQUOR store locator.')
with store_right:
    st.markdown('**Selected store:** ' + ('Tsawwassen (#98)' if store_number == 98 else f'Store #{store_number}'))
    st.markdown('[Find your store number on BCLIQUOR](https://www.bcliquorstores.com/store/locator)')
st.caption('Store inventory is checked for the number above. A store not listed in an inventory response is marked Unverified.')

st.markdown('**Price bands (CAD)**')
for index in range(len(LABELS)):
    key = f'price_band_{index}'
    if key not in st.session_state:
        st.session_state[key] = True
all_col, none_col, _ = st.columns([1, 1, 4])
with all_col:
    if st.button('Select all', use_container_width=True):
        for index in range(len(LABELS)):
            st.session_state[f'price_band_{index}'] = True
with none_col:
    if st.button('Clear all', use_container_width=True):
        for index in range(len(LABELS)):
            st.session_state[f'price_band_{index}'] = False
# Compact rows across the page instead of a long sidebar.
selected_bands = []
for start in range(0, len(LABELS), 5):
    columns = st.columns(5)
    for offset, label in enumerate(LABELS[start:start + 5]):
        index = start + offset
        with columns[offset]:
            if st.checkbox(label, key=f'price_band_{index}'):
                selected_bands.append(label)

rating_col, stars_col, stock_col, confirm_col = st.columns(4)
with rating_col:
    min_votes = st.number_input('More than this many customer ratings', 0, 100000, 40, step=10)
with stars_col:
    min_rating = st.slider('Minimum average customer rating', 0., 5., 4.0, .1)
with stock_col:
    min_bottles = st.number_input('Minimum bottles at selected store', 1, 1000, 1)
with confirm_col:
    confirmed_only = st.checkbox('Only show confirmed store stock', value=True)
if st.button('Clear data cache'):
    catalogue.clear(); stock.clear(); photo.clear()
    st.info('Cache cleared. Click Find wines to refresh.')

if st.button('Find wines', type='primary'):
    if not selected_categories:
        st.warning('Select at least one wine category.')
    elif not selected_bands:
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
                categories = product_categories(item)
                if not categories.intersection(selected_categories):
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
                                'Type': str(item.get('productType') or 'Wine') + ' - ' + str(item.get('redVarietal') or item.get('whiteVarietal') or item.get('grapeType') or 'Other'),
                                'Region': region, 'Sweetness': '00 - Dry' if sweetness == '00' else sweetness,
                                'Price band': band, 'Price': price, 'Rating': round(rating, 1),
                                'Ratings': votes, 'Stock': None, 'Status': 'Unverified',
                                'Link': BASE + '/product/' + sku, 'SKU': sku})
            if matches:
                progress = st.progress(0, f'Checking Store #{store_number} inventory')
                with ThreadPoolExecutor(max_workers=8) as pool:
                    jobs = {pool.submit(stock, row['SKU'], store_number): row for row in matches}
                    for i, future in enumerate(as_completed(jobs), 1):
                        row = jobs[future]
                        row['Stock'], row['Status'] = future.result()
                        progress.progress(i / len(jobs), f'Inventory {i}/{len(jobs)}')
                progress.empty()
            st.session_state['wines'] = pd.DataFrame(matches)
            st.session_state['scanned'] = len(products)
            st.session_state['searched_store'] = store_number
            st.session_state['search_categories'] = tuple(selected_categories)
            st.session_state['search_bands'] = tuple(selected_bands)
            st.session_state['search_votes'] = min_votes
            st.session_state['search_rating'] = min_rating
        except Exception as e:
            st.error(f'Search failed: {e}')

if 'wines' in st.session_state and (st.session_state.get('searched_store') != store_number or st.session_state.get('search_categories') != tuple(selected_categories)):
    st.warning('Store or wine categories changed. Click Find wines to refresh the results.')
elif 'wines' in st.session_state:
    df = st.session_state['wines']
    if df.empty:
        st.info('No wines meet those criteria.')
    else:
        in_stock = df['Stock'].apply(lambda x: x is not None and x >= min_bottles)
        results = df[in_stock].copy() if confirmed_only else df.copy()
        results = results.sort_values(['Rating', 'Ratings'], ascending=False)
        st.success(f"Scanned {st.session_state['scanned']:,} wines. {len(df)} meet price/rating filters; {int(in_stock.sum())} have confirmed stock at Store #{store_number}.")
        st.caption('Changing price or rating thresholds requires clicking Find wines again. Stock-only and display-band selections update immediately.')
        available_bands = [b for b in LABELS if b in set(results['Price band'])]
        display_bands = st.multiselect('Show these price bands in the results', available_bands,
                                      default=available_bands, key='display_bands')
        results = results[results['Price band'].isin(display_bands)]
        # Streamlit's dataframe headers sort but do not provide Excel-style
        # dropdown filtering. Place compact, immediately applied filters above it.
        st.caption(f'{len(results)} wines available. Use the dropdown arrows in the Type and Region column headings to filter.')
        st.download_button('⬇ Download displayed wines (CSV)', results.to_csv(index=False).encode('utf-8'),
                           f'bc_wines_store_{store_number}.csv', 'text/csv')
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
            # HTML grid provides Excel-like filtering directly in column headers.
            # No external JavaScript, network resources, or extra dependencies.
            records = table[columns].where(pd.notnull(table[columns]), None).to_dict('records')
            for rec in records:
                rec['Bottle'] = rec['Bottle'] or ''
                rec['Stock'] = None if pd.isna(rec['Stock']) else int(rec['Stock'])
            payload = json.dumps(records, ensure_ascii=True).replace('<', '\u003c').replace('>', '\u003e')
            grid_html = r"""
<style>
#gridRoot{font:12px system-ui,Arial,sans-serif;color:#222;background:white;height:695px;display:flex;flex-direction:column}
#gridRoot .scroll{overflow:auto;flex:1;border:1px solid #ddd;border-radius:5px}
#gridRoot table{border-collapse:collapse;min-width:760px;width:100%;table-layout:fixed}
#gridRoot th,#gridRoot td{border-bottom:1px solid #e8e8e8;padding:4px 3px;text-align:left;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#gridRoot th{background:#f4f5f6;position:sticky;top:0;z-index:2;font-weight:600}
#gridRoot tr:hover td{background:#f7faff}
#gridRoot th button{border:0;background:transparent;cursor:pointer;font:inherit;padding:0;color:#222}
#gridRoot th button:focus-visible,#gridRoot select:focus-visible{outline:2px solid #0067b8}
#gridRoot th .filter{display:block;width:100%;font:11px system-ui;margin-top:3px;border:1px solid #bbb;background:white;border-radius:3px;max-width:100%}
#gridRoot a{color:#0067b8;text-decoration:none}
#gridRoot .num{text-align:right}
#gridRoot img{height:29px;max-width:25px;object-fit:contain;display:block;margin:auto}
#gridRoot .status{padding:5px;color:#555;font-size:11px}
</style>
<div id="gridRoot"><div class="status" id="gridCount"></div><div class="scroll"><table><colgroup>
<col style="width:32px"><col style="width:22%"><col style="width:10%"><col style="width:10%"><col style="width:76px"><col style="width:48px"><col style="width:42px"><col style="width:53px"><col style="width:43px">
</colgroup><thead><tr>
<th>Bottle</th><th><button data-sort="Wine">Wine ↕</button></th>
<th>Type<select class="filter" id="typeFilter" aria-label="Filter Type"><option value="">All types</option></select></th>
<th>Region<select class="filter" id="regionFilter" aria-label="Filter Region"><option value="">All regions</option></select></th>
<th><button data-sort="Price band">Band ↕</button></th><th class="num"><button data-sort="Price">Price ↕</button></th>
<th class="num"><button data-sort="Rating">Stars ↕</button></th><th class="num"><button data-sort="Ratings"># Reviews ↕</button></th>
<th class="num"><button data-sort="Stock">Stock ↕</button></th>
</tr></thead><tbody id="wineRows"></tbody></table></div></div>
<script>
(function(){
 const root=document.getElementById('gridRoot'), data=__DATA__;
 const body=root.querySelector('#wineRows'), type=root.querySelector('#typeFilter'), region=root.querySelector('#regionFilter'), count=root.querySelector('#gridCount');
 const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 function fill(select,values){for(const value of [...new Set(values)].sort()){const opt=document.createElement('option');opt.value=value;opt.textContent=value;select.appendChild(opt)}}
 fill(type,data.map(r=>r.Type));fill(region,data.map(r=>r.Region));
 let sort='Rating',ascending=false;
 function draw(){
  let rows=data.filter(r=>(!type.value||r.Type===type.value)&&(!region.value||r.Region===region.value));
  rows.sort((a,b)=>{let x=a[sort],y=b[sort];let v=(typeof x==='number'&&typeof y==='number')?x-y:String(x??'').localeCompare(String(y??''));return ascending?v:-v});
  count.textContent=rows.length+' of '+data.length+' wines shown. Filter Type or Region in the column header; click other headers to sort.';
  body.innerHTML=rows.map(r=>'<tr><td>'+(r.Bottle?'<img loading="lazy" src="'+esc(r.Bottle)+'" alt="Bottle">':'')+'</td><td title="'+esc(r.Wine)+'"><a href="'+esc(r.Link)+'" target="_blank" rel="noopener noreferrer">'+esc(r.Wine)+'</a></td><td title="'+esc(r.Type)+'">'+esc(r.Type)+'</td><td title="'+esc(r.Region)+'">'+esc(r.Region)+'</td><td>'+esc(r['Price band'])+'</td><td class="num">$'+Number(r.Price).toFixed(2)+'</td><td class="num">'+Number(r.Rating).toFixed(1)+'</td><td class="num">'+esc(r.Ratings)+'</td><td class="num">'+esc(r.Stock??'')+'</td></tr>').join('');
 }
 type.addEventListener('change',draw);region.addEventListener('change',draw);
 root.querySelectorAll('button[data-sort]').forEach(btn=>btn.addEventListener('click',()=>{const field=btn.dataset.sort;ascending=sort===field?!ascending:field==='Wine'||field==='Price band';sort=field;draw()}));
 draw();
})();
</script>
""".replace('__DATA__', payload)
            components.html(grid_html, height=735, scrolling=False)
            with st.expander('Inventory verification details'):
                st.dataframe(results[['Wine', 'SKU', 'Stock', 'Status']], hide_index=True)

st.caption('Independent tool, not affiliated with BCLIQUOR. Inventory can change; confirm with the store before travelling. Prices exclude taxes and deposits.')
