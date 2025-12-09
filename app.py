import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import numpy as np
import io
import os
import re

# ページ設定
st.set_page_config(page_title="トレード資産詳細分析", layout="wide")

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

        # フラグ付与: トレード
        df['IsTrade'] = df['Type'].isin(['buy', 'sell'])

        # --- 【重要】入金・出金・CBの分類ロジック ---
        # 1. Typeがbalanceであること
        is_balance = df['Type'] == 'balance'
        
        # 2. コメント判定用（小文字化）
        comments = df['Comment'].str.lower()
        
        # 入金 (Deposit): balanceかつプラス、かつコメントにdepositが含まれる(あるいはtransferのプラス)
        # ※CBと区別するため、「deposit」という単語を優先判定
        df['IsDeposit'] = is_balance & (df['Profit'] > 0) & (comments.str.contains('deposit'))

        # 出金 (Withdrawal): balanceかつマイナス
        df['IsWithdrawal'] = is_balance & (df['Profit'] < 0)

        # CB (Cashback): balanceかつプラス、かつ入金判定されなかったもの
        df['IsCashback'] = is_balance & (df['Profit'] > 0) & (~df['IsDeposit'])

        # 計算用カラム作成
        df['TradeProfit_Swap'] = 0.0
        df.loc[df['IsTrade'], 'TradeProfit_Swap'] = df['Profit'] + df['Swap']

        # 日次損益（資産推移用：すべて合算）
        df['TotalFlow'] = 0.0
        df.loc[df['IsTrade'], 'TotalFlow'] = df['TradeProfit_Swap']
        df.loc[df['IsDeposit'], 'TotalFlow'] = df['Profit']
        df.loc[df['IsWithdrawal'], 'TotalFlow'] = df['Profit']
        df.loc[df['IsCashback'], 'TotalFlow'] = df['Profit']

        df = df.sort_values('Open Time')
        return df
    except Exception as e:
        return None

# --- 指標算出関数 ---
def calculate_metrics(df_calc, is_overall=False):
    if len(df_calc) == 0:
        return None

    # 各カテゴリの合計算出
    trade_pl = df_calc[df_calc['IsTrade']]['TradeProfit_Swap'].sum()
    
    if is_overall:
        deposit = df_calc[df_calc['IsDeposit']]['Profit'].sum()
        withdrawal = df_calc[df_calc['IsWithdrawal']]['Profit'].sum()
        cashback = df_calc[df_calc['IsCashback']]['Profit'].sum()
    else:
        deposit = 0
        withdrawal = 0
        cashback = 0
    
    # 口座残高の最終増減 (全て合算)
    total_net_pl = trade_pl + deposit + withdrawal + cashback

    # トレード指標（勝率など）
    df_trades = df_calc[df_calc['IsTrade']]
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

    # ドローダウン (資産推移ベース)
    target_col = 'TotalFlow' if is_overall else 'TradeProfit_Swap'
    cumulative = df_calc.sort_values('Open Time')[target_col].cumsum()
    running_max = cumulative.cummax()
    drawdown = cumulative - running_max
    max_drawdown_val = abs(drawdown.min())

    return {
        "Total Balance Change": total_net_pl, # 残高増減
        "Trade PL": trade_pl,
        "Deposit": deposit,
        "Withdrawal": withdrawal,
        "Cashback": cashback,
        "Count": count,
        "Win Rate": win_rate,
        "PF": pf,
        "RR": risk_reward,
        "Max DD": max_drawdown_val
    }

# --- HTMLレポート生成関数 ---
def generate_html_report(metrics, df_symbol, monthly_data, fig_equity, fig_symbol):
    style = """
    <style>
        body { font-family: 'Helvetica Neue', Arial, sans-serif; color: #333; max-width: 1000px; margin: 0 auto; padding: 20px; }
        h1, h2 { color: #2C3E50; border-bottom: 2px solid #eee; padding-bottom: 10px; }
        .metric-container { display: flex; flex-wrap: wrap; gap: 15px; margin-bottom: 20px; }
        .metric-box { background: #f8f9fa; border: 1px solid #ddd; padding: 10px; border-radius: 6px; flex: 1; min-width: 140px; text-align: center; }
        .metric-value { font-size: 20px; font-weight: bold; color: #00CC96; }
        .metric-label { font-size: 13px; color: #666; margin-bottom: 5px; }
        .neg { color: #D62728; }
        table { width: 100%; border-collapse: collapse; margin: 20px 0; font-size: 14px; }
        th, td { padding: 10px; border: 1px solid #ddd; text-align: right; }
        th { background-color: #f2f2f2; text-align: center; }
        tr:nth-child(even) { background-color: #f9f9f9; }
        .footer { margin-top: 50px; font-size: 12px; color: #999; text-align: center; }
    </style>
    """

    # 数値の色分け処理
    def fmt_val(val, is_currency=True):
        color = 'neg' if val < 0 else ''
        text = f"{val:,.0f}" if is_currency else f"{val:.2f}"
        return f'<span class="{color}">{text}</span>'

    metrics_html = f"""
    <h3>💰 資金内訳</h3>
    <div class="metric-container">
        <div class="metric-box"><div class="metric-label">入金 (Deposit)</div><div class="metric-value">{fmt_val(metrics['Deposit'])}</div></div>
        <div class="metric-box"><div class="metric-label">出金 (Withdrawal)</div><div class="metric-value">{fmt_val(metrics['Withdrawal'])}</div></div>
        <div class="metric-box"><div class="metric-label">CB (Cashback)</div><div class="metric-value">{fmt_val(metrics['Cashback'])}</div></div>
        <div class="metric-box"><div class="metric-label">トレード損益</div><div class="metric-value">{fmt_val(metrics['Trade PL'])}</div></div>
        <div class="metric-box" style="background:#e8f5e9; border-color:#81c784;"><div class="metric-label">口座残高増減</div><div class="metric-value">{fmt_val(metrics['Total Balance Change'])}</div></div>
    </div>
    <h3>📈 トレード効率</h3>
    <div class="metric-container">
        <div class="metric-box"><div class="metric-label">PF</div><div class="metric-value">{metrics['PF']:.2f}</div></div>
        <div class="metric-box"><div class="metric-label">勝率</div><div class="metric-value">{metrics['Win Rate']:.1f}%</div></div>
        <div class="metric-box"><div class="metric-label">R/R</div><div class="metric-value">{metrics['RR']:.2f}</div></div>
        <div class="metric-box"><div class="metric-label">最大ドローダウン</div><div class="metric-value neg">-{metrics['Max DD']:,.0f}</div></div>
    </div>
    """

    plot_equity = fig_equity.to_html(full_html=False, include_plotlyjs='cdn')
    plot_symbol = fig_symbol.to_html(full_html=False, include_plotlyjs='cdn')
    
    # テーブルHTML化
    table_symbol = df_symbol.to_html(classes='table', index=False, float_format=lambda x: '{:,.2f}'.format(x))
    table_monthly = monthly_data.to_html(classes='table', index=False, float_format=lambda x: '{:,.0f}'.format(x))
    
    html_content = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="UTF-8">
        <title>Trade Analysis Report</title>
        {style}
    </head>
    <body>
        <h1>📊 トレード資産分析レポート</h1>
        
        <h2>1. パフォーマンス概要</h2>
        {metrics_html}
        
        <h2>2. 資産推移 (口座残高)</h2>
        {plot_equity}
        
        <h2>3. 月別資金推移 (Breakdown)</h2>
        {table_monthly}

        <h2>4. 通貨ペア別成績 (トレードのみ)</h2>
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
st.title("📊 トレード資産詳細分析")

uploaded_file = st.file_uploader("CSVファイルをアップロード", type=['csv'])

if uploaded_file is not None:
    raw_df = process_data(uploaded_file)
    
    if raw_df is not None:
        # トレード、入金、出金、CBすべてを含む
        target_df = raw_df[raw_df['IsTrade'] | raw_df['IsDeposit'] | raw_df['IsWithdrawal'] | raw_df['IsCashback']].copy()
        
        # --- 計算処理 ---
        overall = calculate_metrics(target_df, is_overall=True)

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
        
        # --- 月別集計（カテゴリ別） ---
        # 月ごとにグループ化して各項目を合計
        monthly_grp = target_df.groupby('Month').agg({
            'IsDeposit': lambda x: target_df.loc[x.index, 'Profit'].sum(),
            'IsWithdrawal': lambda x: target_df.loc[x.index, 'Profit'].sum(),
            'IsCashback': lambda x: target_df.loc[x.index, 'Profit'].sum(),
            'TradeProfit_Swap': 'sum'
        }).rename(columns={
            'IsDeposit': 'Deposit', 
            'IsWithdrawal': 'Withdrawal', 
            'IsCashback': 'CB', 
            'TradeProfit_Swap': 'Trade PL'
        })
        monthly_grp['Net Change'] = monthly_grp.sum(axis=1) # 月間純増減
        monthly_grp = monthly_grp.reset_index()
        monthly_grp['Month'] = monthly_grp['Month'].astype(str)

        # --- グラフ作成 ---
        daily_agg = target_df.groupby('Open Time')[['TotalFlow']].sum().reset_index().sort_values('Open Time')
        daily_agg['Cumulative'] = daily_agg['TotalFlow'].cumsum()
        fig_equity = go.Figure(go.Scatter(x=daily_agg['Open Time'], y=daily_agg['Cumulative'], fill='tozeroy', line=dict(color='#00CC96')))
        fig_equity.update_layout(title="口座残高推移 (入出金・CB込)", height=400)

        df_symbol = pd.DataFrame(symbol_data_list)
        fig_symbol = px.bar(df_symbol, x='Symbol', y='Trade PL', color='Trade PL', color_continuous_scale='RdYlGn', title="通貨ペア別損益")
        
        # --- HTMLレポート作成 ---
        html_report = generate_html_report(overall, df_symbol, monthly_grp, fig_equity, fig_symbol)

        # --- ダウンロードボタン ---
        st.success("✅ 分析完了！")
        col_btn1, col_btn2 = st.columns(2)
        with col_btn1:
            st.download_button(
                label="📥 レポートダウンロード (HTML)",
                data=html_report,
                file_name="trade_report.html",
                mime="text/html",
                use_container_width=True
            )
        with col_btn2:
            st.download_button(
                label="📄 生データ (CSV)",
                data=raw_df.to_csv(index=False).encode('utf-8'),
                file_name="raw_data.csv",
                mime="text/csv",
                use_container_width=True
            )

        st.divider()

        # --- 画面表示 ---
        st.header("1. パフォーマンス概要")
        
        # 資金内訳
        st.subheader("💰 資金内訳")
        col1, col2, col3, col4, col5 = st.columns(5)
        col1.metric("入金 (Deposit)", f"{overall['Deposit']:,.0f}", delta_color="off")
        col2.metric("出金 (Withdrawal)", f"{overall['Withdrawal']:,.0f}", delta_color="inverse") # 出金は赤字がいいかも
        col3.metric("CB (Cashback)", f"{overall['Cashback']:,.0f}", delta_color="off")
        col4.metric("トレード損益", f"{overall['Trade PL']:,.0f}", delta_color="normal")
        col5.metric("口座残高増減", f"{overall['Total Balance Change']:,.0f}", help="入出金・CB・トレード全ての合計")

        # トレード指標
        st.subheader("📈 トレード効率")
        d1, d2, d3, d4 = st.columns(4)
        d1.metric("PF", f"{overall['PF']:.2f}")
        d2.metric("勝率", f"{overall['Win Rate']:.1f}%")
        d3.metric("R/R", f"{overall['RR']:.2f}")
        d4.metric("最大ドローダウン", f"-{overall['Max DD']:,.0f}", delta_color="inverse")

        st.plotly_chart(fig_equity, use_container_width=True)
        
        # 月別内訳テーブル
        st.subheader("📅 月別 資金移動詳細")
        st.dataframe(
            monthly_grp.style.format({
                "Deposit": "{:,.0f}", "Withdrawal": "{:,.0f}", "CB": "{:,.0f}", 
                "Trade PL": "{:,.0f}", "Net Change": "{:,.0f}"
            }).background_gradient(subset=['Net Change'], cmap='RdYlGn'),
            use_container_width=True
        )

        st.markdown("---")
        st.header("2. 通貨ペア別成績 (トレードのみ)")
        st.dataframe(df_symbol.style.format({"Trade PL": "{:,.0f}", "PF": "{:.2f}", "Win Rate": "{:.1f}", "RR": "{:.2f}", "Max DD": "{:,.0f}"}).background_gradient(subset=['Trade PL'], cmap='RdYlGn'), use_container_width=True)
        st.plotly_chart(fig_symbol, use_container_width=True)

    else:
        st.warning("CSVを確認してください")
