import streamlit as st
import pandas as pd
import requests
import time
import math
from datetime import datetime
import plotly.express as px
import plotly.graph_objects as go

# Constants
DERIBIT_API_URL = "https://www.deribit.com/api/v2/public/"

def norm_cdf(x):
    return (1.0 + math.erf(x / math.sqrt(2.0))) / 2.0

def get_sentiment():
    try:
        r = requests.get("https://api.alternative.me/fng/").json()
        return int(r['data'][0]['value']), r['data'][0]['value_classification']
    except: return 50, "Neutral"

def get_btc_index():
    try:
        response = requests.get(f"{DERIBIT_API_URL}get_index_price?index_name=btc_usd")
        return response.json().get('result', {}).get('index_price', 0)
    except: return 0

def get_iv_metrics():
    try:
        end = int(time.time() * 1000)
        start = end - (30 * 86400 * 1000)
        params = {"currency": "BTC", "start_timestamp": start, "end_timestamp": end, "resolution": "1D"}
        dvol_data = requests.get(f"{DERIBIT_API_URL}get_volatility_index_data", params=params).json()
        rv_data = requests.get(f"{DERIBIT_API_URL}get_historical_volatility?currency=BTC").json()
        rv_30d = rv_data['result'][-1][1] if 'result' in rv_data and rv_data['result'] else 0
        if 'result' in dvol_data and 'data' in dvol_data['result']:
            vols = [d[1] for d in dvol_data['result']['data']]
            if vols:
                curr_v, v_min, v_max = vols[-1], min(vols), max(vols)
                rank = (curr_v - v_min) / (v_max - v_min) * 100 if v_max > v_min else 0
                return round(rank, 1), curr_v, round(rv_30d, 1)
        return 0, 0, 0
    except: return 0, 0, 0

def process_data():
    index_price = get_btc_index()
    instruments = requests.get(f"{DERIBIT_API_URL}get_instruments", params={"currency": "BTC", "kind": "option", "expired": "false"}).json().get('result', [])
    summaries = requests.get(f"{DERIBIT_API_URL}get_book_summary_by_currency", params={"currency": "BTC", "kind": "option"}).json().get('result', [])
    iv_rank, dvol, rv_30d = get_iv_metrics()
    if not instruments or not summaries: return pd.DataFrame(), index_price, (0,0,0)
    inst_lookup = {i['instrument_name']: i for i in instruments}
    data, now = [], time.time() * 1000
    for s in summaries:
        name = s['instrument_name']
        if name not in inst_lookup: continue
        inst = inst_lookup[name]
        ttm_days = (inst['expiration_timestamp'] - now) / (1000 * 60 * 60 * 24)
        if ttm_days < 0.5: continue
        strike, opt_type = inst['strike'], inst['option_type']
        mark_iv = s.get('mark_iv', 0) / 100.0
        bid_btc = s.get('bid_price', 0) or 0
        if bid_btc <= 0: continue
        t, sigma, S, K = ttm_days/365.0, mark_iv, index_price, strike
        if sigma <= 0: continue
        d1 = (math.log(S/K) + (sigma**2/2)*t) / (sigma*math.sqrt(t))
        d2 = d1 - sigma*math.sqrt(t)
        delta = norm_cdf(d1) if opt_type == 'call' else norm_cdf(d1) - 1
        prob_otm = norm_cdf(-d2)*100 if opt_type == 'call' else norm_cdf(d2)*100
        apy = (bid_btc * index_price / (index_price if opt_type == 'call' else strike)) * (365/ttm_days) * 100
        data.append({
            "Instrument": name, "Type": opt_type.upper(), "Strike": strike, 
            "Expiry": datetime.fromtimestamp(inst['expiration_timestamp']/1000).strftime('%m-%d'),
            "APY (%)": round(apy, 1), "Safe%": round(prob_otm, 1), "Delta": round(delta, 2),
            "Price ($)": round(bid_btc * index_price, 0), "IV/RV": round(mark_iv*100/rv_30d, 1) if rv_30d > 0 else 0
        })
    return pd.DataFrame(data), index_price, (iv_rank, dvol, rv_30d)

# UI Setup
st.set_page_config(page_title="BTC Alpha Hub", layout="wide")

st.markdown("""
    <style>
    [data-testid="stMetric"] { 
        border: 1px solid #333; 
        padding: 10px; 
        border-radius: 10px; 
        background: #1e1e1e; 
        height: 105px !important;
        display: flex; 
        flex-direction: column; 
        justify-content: center;
    }
    h1 { font-size: 26px !important; white-space: nowrap; }
    h2 { font-size: 20px !important; }
    </style>
    """, unsafe_allow_html=True)

df, index_price, metrics = process_data()
iv_rank, dvol, rv_30d = metrics
fng_val, fng_label = get_sentiment()

iv_ratio = dvol / rv_30d if rv_30d > 0 else 1.0
if fng_val <= 25: sig_msg, sig_type = "🔴 EXTREME FEAR: Risk High. Caution on Puts.", "error"
elif fng_val <= 50: sig_msg, sig_type = "🟡 FEAR: nervous. 80%+ safe Puts.", "warning"
else: sig_msg, sig_type = "🟢 GREED: Bullish. Covered Calls.", "success"

st.sidebar.title("🎮 Hub Control")
view = st.sidebar.radio("View", ["Alpha Hunter", "Market Overview"])

def draw_header():
    if sig_type == "success": st.success(sig_msg)
    elif sig_type == "error": st.error(sig_msg)
    else: st.warning(sig_msg)

    # 4 Equal Height Metrics
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("BTC Price", f"${index_price:,.0f}", delta=" ")
    m2.metric("IV/RV Ratio", f"{iv_ratio:.2f}x", delta=" ")
    m3.metric("30D IV Rank", f"{iv_rank}%", delta=" ")
    m4.metric("Sentiment", f"{fng_val}", delta=fng_label)
    
    # Centered Gauge Row
    _, gc, _ = st.columns([1, 2, 1])
    with gc:
        fig_g = go.Figure(go.Indicator(
            mode = "gauge+number", value = fng_val, 
            domain = {'x': [0.15, 0.85], 'y': [0, 0.85]},
            gauge = {
                'axis': {'range': [0, 100], 'tickvals': [0, 50, 100], 'tickfont':{'size':12, 'color':'white'}}, 
                'bar': {'color': "rgba(0,0,0,0)"},
                'steps': [
                    {'range': [0, 25], 'color': "#FF4B4B"}, {'range': [25, 50], 'color': "#FFA500"},
                    {'range': [50, 75], 'color': "#90EE90"}, {'range': [75, 100], 'color': "#008000"}]}))
        
        # Centered Gauge Row
        fig_g.update_layout(
            height=140, margin=dict(l=20, r=20, t=30, b=10),
            paper_bgcolor='rgba(0,0,0,0)', plot_bgcolor='rgba(0,0,0,0)'
        )
        st.plotly_chart(fig_g, use_container_width=True)

if view == "Alpha Hunter":
    st.title("🎯 Alpha Hunter Hub")
    draw_header()
    st.divider()
    hunter_df = df[df['Safe%'] >= 80].copy()
    colL, colR = st.columns(2)
    with colL:
        st.subheader("🟢 Top Puts (CSP)")
        st.dataframe(hunter_df[hunter_df['Type'] == 'PUT'].sort_values("APY (%)", ascending=False).head(10)[["Strike", "APY (%)", "Safe%", "Expiry"]], use_container_width=True, hide_index=True)
    with colR:
        st.subheader("🔵 Top Calls (CC)")
        st.dataframe(hunter_df[hunter_df['Type'] == 'CALL'].sort_values("APY (%)", ascending=False).head(10)[["Strike", "APY (%)", "Safe%", "Expiry"]], use_container_width=True, hide_index=True)
    st.plotly_chart(px.scatter(hunter_df, x="Safe%", y="APY (%)", color="Type", size="APY (%)", hover_name="Instrument").update_layout(height=300), use_container_width=True)

else:
    st.title("📊 Market Overview")
    draw_header()
    st.divider()
    f1, f2 = st.columns(2)
    sel_exp = f1.selectbox("Filter Expiry", ["All"] + sorted(df['Expiry'].unique()))
    sel_typ = f2.selectbox("Filter Type", ["ALL", "CALL", "PUT"])
    m_df = df.copy()
    if sel_exp != "All": m_df = m_df[m_df['Expiry'] == sel_exp]
    if sel_typ != "ALL": m_df = m_df[m_df['Type'] == sel_typ]
    st.dataframe(m_df.sort_values("Strike")[["Strike", "Type", "Price ($)", "Delta", "Expiry"]], use_container_width=True, hide_index=True)

if st.button('🔄 Refresh Hub'): st.rerun()
st.caption(f"Last Refresh: {datetime.now().strftime('%H:%M:%S')}")
