import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urljoin
import requests
import pandas as pd
import streamlit as st
from bs4 import BeautifulSoup

BASE='https://www.bcliquorstores.com'
HEADERS={'User-Agent':'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36','Accept':'text/html,application/xhtml+xml'}
st.set_page_config(page_title='Tsawwassen Red Wine Finder',layout='wide')
st.title('🍷 Tsawwassen Red Wine Finder')
st.caption('BCLIQUOR customer ratings. Tsawwassen Store #98. Prototype: store availability is not yet verified.')

@st.cache_data(ttl=1800)
def get_catalog(page):
    r=requests.get(BASE+'/product-catalogue',params={'category':'wine','type':'red wine','sort':'name.raw:asc','page':page},headers=HEADERS,timeout=25)
    r.raise_for_status()
    html=r.text.replace('\\/','/')
    soup=BeautifulSoup(html,'html.parser')
    links=set()
    for a in soup.select('a[href]'):
        m=re.search(r'/product/(\d{3,9})(?:\D|$)',a.get('href',''))
        if m: links.add(m.group(1))
    for m in re.finditer(r'(?:https?://www\.bcliquorstores\.com)?/product/(\d{3,9})(?:\D|$)',html):
        links.add(m.group(1))
    return sorted(links),r.status_code,len(r.content),soup.title.get_text(' ',strip=True) if soup.title else '(no title)'

@st.cache_data(ttl=1800)
def get_detail(sku):
    r=requests.get(BASE+'/product/'+sku,headers=HEADERS,timeout=25)
    r.raise_for_status()
    soup=BeautifulSoup(r.text,'html.parser')
    text=soup.get_text(' ',strip=True)
    title=soup.find('h1')
    rating=re.search(r'([0-5](?:\.\d+)?)\s+from\s+([\d,]+)\s+ratings?',text,re.I)
    price=re.search(r'\$\s*(\d+\.\d{2})',text)
    return {'Wine':title.get_text(' ',strip=True) if title else sku,'SKU':sku,'Price':float(price.group(1)) if price else None,'Rating':float(rating.group(1)) if rating else None,'Ratings':int(rating.group(2).replace(',','')) if rating else 0,'Tsawwassen stock':'Unverified','Product':BASE+'/product/'+sku}

with st.sidebar:
    st.header('Filters')
    bands=st.multiselect('Price bands (CAD)',['Up to $20','$20.01 to $30'],default=['Up to $20','$20.01 to $30'])
    minimum=st.number_input('More than this many ratings',0,100000,40)
    stars=st.slider('Minimum average rating',0.,5.,3.7,.1)
    pages=st.number_input('Catalogue pages to scan',1,100,10)
    st.info('Inventory lookup is not yet reliable. Results are NOT confirmed in stock at Tsawwassen.')
if st.button('Find wines',type='primary'):
    if not bands: st.warning('Select a price band.'); st.stop()
    skus=set(); errors=[]; diag=[]
    progress=st.progress(0,'Reading catalogue')
    for i in range(1,int(pages)+1):
        try:
            found,status,size,title=get_catalog(i)
            diag.append(f'Page {i}: HTTP {status}, {size} bytes, {len(found)} product links, title: {title}')
            skus.update(found)
            if not found: break
        except Exception as e:
            errors.append(f'Page {i}: {type(e).__name__}: {e}')
            break
        progress.progress(i/int(pages),f'Reading catalogue page {i}/{pages}')
    if not skus:
        progress.empty()
        st.error('No products could be extracted. The BCLIQUOR site may load product listings using JavaScript or restrict automated access.')
        st.code('\n'.join(diag+errors) or 'No diagnostic data',language='text')
        st.stop()
    rows=[]
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures=[pool.submit(get_detail,sku) for sku in sorted(skus)]
        for n,f in enumerate(as_completed(futures),1):
            try:
                row=f.result()
                price=row['Price']
                if price is not None and ((price<=20 and 'Up to $20' in bands) or (20<price<=30 and '$20.01 to $30' in bands)) and row['Ratings']>minimum and row['Rating'] is not None and row['Rating']>=stars:
                    row['Price band']='Up to $20' if price<=20 else '$20.01 to $30'
                    rows.append(row)
            except Exception as e:
                if len(errors)<5: errors.append(f'Product request: {type(e).__name__}: {e}')
            progress.progress(n/len(futures),f'Reading ratings {n}/{len(futures)}')
    progress.empty()
    if errors:
        with st.expander('Request diagnostics'):
            st.code('\n'.join(errors),language='text')
    if not rows:
        st.warning(f'No qualifying wines among {len(skus)} product links scanned. This does not establish that none exist.')
    else:
        df=pd.DataFrame(rows).sort_values(['Rating','Ratings'],ascending=False)
        st.success(f'{len(df)} wines meet the price and ratings criteria. Tsawwassen stock is UNVERIFIED.')
        st.dataframe(df[['Wine','Price band','Price','Rating','Ratings','Tsawwassen stock','SKU','Product']],hide_index=True,use_container_width=True,column_config={'Product':st.column_config.LinkColumn('BCLIQUOR link')})
        st.download_button('Download CSV',df.to_csv(index=False),'tsawwassen_wines.csv','text/csv')
st.caption('Independent prototype. Prices exclude taxes and deposit; verify availability with BCLIQUOR before travelling.')
