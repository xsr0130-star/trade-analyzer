import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import numpy as np
import io
import os
import re

# ページ設定
st.set_page_config(page_title="トレード資産分析レポート", layout="wide")

# --- データ処理関数 ---
@st.cache_data
def process_data(uploaded_file):
    try:
        try:
            df = pd.read_csv(uploaded_file)
        except UnicodeDecodeError:
            uploaded_file.seek(0)
            df = pd.read_csv(uploaded_file, encoding='utf-16')
        except:
            uploaded_file.seek(0)
            df = pd.read_csv(uploaded_file, encoding='cp932')

        df.columns = df.columns.str.strip()

        # 数値クリーニング
        cols_to_clean = ['Profit', 'Swap', 'Commission', 'Fee', 'Price', 'Size']
        for col in cols_to_clean:
            if col in df.columns:
                df[col] = df[col].astype(str).str.replace(' ', '').str.replace(',', '')
                df[col] = pd.to_numeric(df[col], errors='coerce').fillna(0)

        # 日付処理
        df['Open Time'] = pd.to_datetime(df['Open Time'])
        if df['Open Time'].dt.tz is not None:
            df['Open Time'] = df['Open Time'].dt.tz_localize(None)
            
        df['Date'] = df['Open Time'].dt.date
        df['Month'] = df['Open Time'].dt.to_period('M')

        if 'Comment' not in df.columns:
            df['Comment'] = ""
        df['Comment'] = df['Comment'].fillna("").astype(str)

        # フラグ付与
        df['IsTrade'] = df['Type'].isin(['buy', 'sell'])

        # 【変更点】除外ロジックを撤廃し、balanceタイプはすべて「資金移動(Cashback枠)」とする
        # 入金(Deposit)も出金(Withdrawal)もCBもすべてここで集計します
        df['IsCashback'] = (df['Type'] == 'balance') & (df['Profit'] != 0)

        # 計算用カラム
        df['TradeProfit_Swap'] = 0.0
        df.loc[df['IsTrade'], 'TradeProfit_Swap'] = df['Profit'] + df['Swap']

        df['CashbackAmount'] = 0.0
        df.loc[df['IsCashback'], 'CashbackAmount'] = df['Profit']

        df['TotalPL_Daily'] = 0.0
        df.loc[df['IsTrade'], 'TotalPL_Daily'] = df['TradeProfit_Swap']
        df.loc[df['IsCashback'], 'TotalPL_Daily'] = df['CashbackAmount']

        df = df.sort_values('Open Time')
        return df
    except Exception as e:
        return None

# --- 指標算出関数 ---
def calculate_metrics(df_calc, is_overall=False):
    if len(df_calc) == 0:
        return None

    df_trades = df_calc[df_calc['IsTrade']]
    
    # トレードだけの損益
    trade_pl = df_trades['TradeProfit_Swap'].sum()
    
    # 資金移動（入出金・CB）の合計
    cashback = df_calc['CashbackAmount'].sum() if is_overall else 0
    
    # 総合計（口座残高の増減額）
    total_net_pl = trade_pl + cashback

    profits = df_trades['TradeProfit_Swap']
    wins = profits[profits > 0]
    losses = profits[profits <= 0]
    
    count = len(profits)
    win_rate = (len(wins) / count * 100) if count > 0 else 0
    
    gross_profit = wins.sum()
    gross_loss = abs(losses.sum())
    pf = (gross_profit / gross_loss) if gross_loss > 0 else 0
    
    avg_win = wins.mean() if len(wins) > 0 else 0
    avg_loss = abs(losses.mean()) if len(losses) > 0 else 0
    risk_reward = (avg_win / avg_loss) if avg_loss > 0 else 0

    target_col = 'TotalPL_Daily' if is_overall else 'TradeProfit_Swap'
    cumulative = df_calc.sort_values('Open Time')[target_col].cumsum()
    running_max = cumulative.cummax()
    drawdown = cumulative - running_max
    max_drawdown_val = abs(drawdown.min())

    return {
        "Total Net PL": total_net_pl, # 残高増減
        "Trade PL": trade_pl,         # トレードのみ
        "Cashback": cashback,         # 入出金・CBのみ
        "Count": count,
        "Win Rate": win_rate,
        "PF": pf,
        "RR": risk_reward,
        "Max DD": max_drawdown_val
    }

# --- HTMLレポート生成関数 ---
def generate_html_report(metrics, df_symbol, monthly_cb, fig_equity, fig_symbol):
    style = """
    <style>
        body { font-family: 'Helvetica Neue', Arial, sans-serif; color: #333; max-width: 1000px; margin: 0 auto; padding: 20px; }
        h1, h2 { color: #2C3E50; border-bottom: 2px solid #eee; padding-bottom: 10px; }
        .metric-container { display: flex; flex-wrap: wrap; gap: 20px; margin-bottom: 30px; }
        .metric-box { background: #f8f9fa; border: 1px solid #ddd; padding: 15px; border-radius: 8px; flex: 1; min-width: 150px; text-align: center; }
        .metric-value { font-size: 24px; font-weight: bold; color: #00CC96; }
        .metric-label { font-size: 14px; color: #666; }
        table { width: 100%; border-collapse: collapse; margin: 20px 0; }
        th, td { padding: 12px; border: 1px solid #ddd; text-align: right; }
        th { background-color: #f2f2f2; }
        tr:nth-child(even) { background-color: #f9f9f9; }
        .footer { margin-top: 50px; font-size: 12px; color: #999; text-align: center; }
    </style>
    """

    metrics_html = f"""
    <div class="metric-container">
        <div class="metric-box"><div class="metric-label">口座残高増減(全体)</div><div class="metric-value">{metrics['Total Net PL']:,.0f}</div></div>
        <div class="metric-box"><div class="metric-label">トレード損益</div><div class="metric-value" style="color:#333">{metrics['Trade PL']:,.0f}</div></div>
        <div class="metric-box"><div class="metric-label">入出金・CB計</div><div class="metric-value" style="color:#333">{metrics['Cashback']:,.0f}</div></div>
        <div class="metric-box"><div class="metric-label">最大ドローダウン</div><div class="metric-value" style="color:#D62728">-{metrics['Max DD']:,.0f}</div></div>
    </div>
    <div class="metric-container">
        <div class="metric-box"><div class="metric-label">PF</div><div class="metric-value">{metrics['PF']:.2f}</div></div>
        <div class="metric-box"><div class="metric-label">勝率</div><div class="metric-value">{metrics['Win Rate']:.1f}%</div></div>
        <div class="metric-box"><div class="metric-label">R/R</div><div class="metric-value">{metrics['RR']:.2f}</div></div>
        <div class="metric-box"><div class="metric-label">取引回数</div><div class="metric-value" style="color:#333">{metrics['Count']}</div></div>
    </div>
    """

    plot_equity = fig_equity.to_html(full_html=False, include_plotlyjs='cdn')
    plot_symbol = fig_symbol.to_html(full_html=False, include_plotlyjs='cdn')
    table_symbol = df_symbol.to_html(classes='table', index=False, float_format=lambda x: '{:,.2f}'.format(x))
    
    html_content = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="UTF-8">
        <title>Trade Asset Report</title>
        {style}
    </head>
    <body>
        <h1>📊 トレード資産分析レポート</h1>
        <p>※ 入金・出金・キャッシュバック・トレード損益のすべてを含みます。</p>
        
        <h2>1. パフォーマンス概要</h2>
        {metrics_html}
        
        <h2>2. 資産推移 (残高推移)</h2>
        {plot_equity}
        
        <h2>3. 通貨ペア別成績 (トレードのみ)</h2>
        {plot_symbol}
        {table_symbol}
        
        <div class="footer">
            <p>※ このファイルを開いた状態で「印刷(Ctrl+P)」→「PDFとして保存」を選択すると、きれいなPDFレポートとして保存できます。</p>
        </div>
    </body>
    </html>
    """
    return html_content

# --- メインアプリ ---
st.title("📊 トレード資産分析レポート")

uploaded_file = st.file_uploader("CSVファイルをアップロード", type=['csv'])

if uploaded_file is not None:
    raw_df = process_data(uploaded_file)
    
    if raw_df is not None:
        target_df = raw_df[raw_df['IsTrade'] | raw_df['IsCashback']].copy()
        
        # --- 計算処理 ---
        overall_metrics = calculate_metrics(target_df, is_overall=True)

        trade_items = raw_df[raw_df['IsTrade']]['Item'].dropna().unique().tolist()
        symbol_data_list = []
        for item in trade_items:
            sub_df = raw_df[(raw_df['IsTrade']) & (raw_df['Item'] == item)]
            m = calculate_metrics(sub_df, is_overall=False)
            if m:
                symbol_data_list.append({
                    "Symbol": item,
                    "Trade PL": m['Trade PL'],
                    "PF": m['PF'],
                    "Win Rate": m['Win Rate'],
                    "RR": m['RR'],
                    "Count": m['Count'],
                    "Max DD": m['Max DD']
                })
        
        # 月別資金移動（入出金+CB）
        monthly_cb = raw_df[raw_df['IsCashback']].groupby('Month')['CashbackAmount'].sum().reset_index()
        monthly_cb['Month'] = monthly_cb['Month'].astype(str)

        # --- グラフ作成 ---
        daily_agg = target_df.groupby('Open Time')[['TotalPL_Daily']].sum().reset_index().sort_values('Open Time')
        daily_agg['Cumulative'] = daily_agg['TotalPL_Daily'].cumsum()
        fig_equity = go.Figure(go.Scatter(x=daily_agg['Open Time'], y=daily_agg['Cumulative'], fill='tozeroy', line=dict(color='#00CC96')))
        fig_equity.update_layout(title="口座残高推移 (入出金反映)", height=400)

        df_symbol = pd.DataFrame(symbol_data_list)
        fig_symbol = px.bar(df_symbol, x='Symbol', y='Trade PL', color='Trade PL', color_continuous_scale='RdYlGn', title="通貨ペア別損益")
        
        # --- HTMLレポート作成 ---
        html_report = generate_html_report(overall_metrics, df_symbol, monthly_cb, fig_equity, fig_symbol)

        # --- ダウンロードエリア ---
        st.success("✅ 分析完了！")
        
        col_btn1, col_btn2 = st.columns(2)
        with col_btn1:
            st.download_button(
                label="📥 完璧なレポートをダウンロード (HTML)",
                data=html_report,
                file_name="trade_report.html",
                mime="text/html",
                use_container_width=True
            )
        with col_btn2:
            st.download_button(
                label="📄 生データをダウンロード (CSV)",
                data=raw_df.to_csv(index=False).encode('utf-8'),
                file_name="raw_data.csv",
                mime="text/csv",
                use_container_width=True
            )

        st.divider()

        # --- 画面表示 ---
        st.header("1. 全体成績 (Overall)")
        st.caption("※入出金も含めた口座全体の動きです")
        
        k1, k2, k3, k4 = st.columns(4)
        k1.metric("口座残高増減", f"{overall_metrics['Total Net PL']:,.0f}", help="入金 - 出金 + トレード損益 + CB")
        k2.metric("トレード損益", f"{overall_metrics['Trade PL']:,.0f}", delta_color="off")
        k3.metric("入出金・CB計", f"{overall_metrics['Cashback']:,.0f}", delta_color="off", help="入金はプラス、出金はマイナス、CBはプラス")
        k4.metric("最大ドローダウン", f"-{overall_metrics['Max DD']:,.0f}", delta_color="inverse")

        d1, d2, d3, d4 = st.columns(4)
        d1.metric("PF", f"{overall_metrics['PF']:.2f}")
        d2.metric("勝率", f"{overall_metrics['Win Rate']:.1f}%")
        d3.metric("R/R", f"{overall_metrics['RR']:.2f}")
        d4.metric("回数", f"{overall_metrics['Count']}回")

        st.plotly_chart(fig_equity, use_container_width=True)
        
        # 月別表
        if not monthly_cb.empty:
            st.subheader("月別 資金移動内訳 (入出金・CB)")
            col_cb1, col_cb2 = st.columns([1, 2])
            with col_cb1:
                st.dataframe(monthly_cb.style.format({"CashbackAmount": "{:,.0f}"}), use_container_width=True, hide_index=True)
            with col_cb2:
                st.plotly_chart(px.bar(monthly_cb, x='Month', y='CashbackAmount', text_auto=True, title="月ごとの資金移動額").update_layout(height=250), use_container_width=True)

        st.markdown("---")
        st.header("2. 通貨ペア別成績 (トレードのみ)")
        st.dataframe(df_symbol.style.format({"Trade PL": "{:,.0f}", "PF": "{:.2f}", "Win Rate": "{:.1f}", "RR": "{:.2f}", "Max DD": "{:,.0f}"}).background_gradient(subset=['Trade PL'], cmap='RdYlGn'), use_container_width=True)
        st.plotly_chart(fig_symbol, use_container_width=True)

    else:
        st.warning("CSVを確認してください")
