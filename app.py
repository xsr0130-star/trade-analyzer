import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import numpy as np
import io
import os

# ページ設定
st.set_page_config(page_title="トレード＆キャッシュバック分析ツール", layout="wide")

# --- データ処理関数 ---
def process_data(uploaded_file):
    try:
        # ファイル読み込み（エンコーディング対応）
        try:
            df = pd.read_csv(uploaded_file)
        except UnicodeDecodeError:
            uploaded_file.seek(0)
            df = pd.read_csv(uploaded_file, encoding='utf-16')
        except:
            uploaded_file.seek(0)
            df = pd.read_csv(uploaded_file, encoding='cp932')

        df.columns = df.columns.str.strip()

        # 数値データのクリーニング（スペース区切りやカンマを除去）
        cols_to_clean = ['Profit', 'Swap', 'Commission', 'Fee', 'Price', 'Size']
        for col in cols_to_clean:
            if col in df.columns:
                df[col] = df[col].astype(str).str.replace(' ', '').str.replace(',', '')
                df[col] = pd.to_numeric(df[col], errors='coerce').fillna(0)

        # 日付変換
        df['Open Time'] = pd.to_datetime(df['Open Time'])
        df['Date'] = df['Open Time'].dt.date
        df['Month'] = df['Open Time'].dt.to_period('M') # 月別集計用

        # Comment列がない場合の対応
        if 'Comment' not in df.columns:
            df['Comment'] = ""
        df['Comment'] = df['Comment'].fillna("").astype(str)

        # --- フラグ付与ロジック ---
        
        # 1. トレード行（buy/sell）
        df['IsTrade'] = df['Type'].isin(['buy', 'sell'])

        # 2. キャッシュバック行（balanceのうち、入出金を除いたもの）
        # Deposit(入金)やTransfer(移動)などのキーワードが含まれないbalance行をキャッシュバックとみなす
        exclude_keywords = ['deposit', 'transfer', 'initial', 'withdrawal']
        condition_balance = df['Type'] == 'balance'
        condition_not_excluded = ~df['Comment'].str.lower().str.contains('|'.join(exclude_keywords))
        
        # キャッシュバック判定 (balance かつ 除外ワードなし かつ 0ではない)
        df['IsCashback'] = condition_balance & condition_not_excluded & (df['Profit'] != 0)

        # --- 数値計算 ---
        
        # トレード損益（売買益 + Swap）※キャッシュバックは含まない
        df['TradeProfit_Swap'] = 0.0
        df.loc[df['IsTrade'], 'TradeProfit_Swap'] = df['Profit'] + df['Swap']

        # キャッシュバック額（Profit列の値を採用）
        df['CashbackAmount'] = 0.0
        df.loc[df['IsCashback'], 'CashbackAmount'] = df['Profit']

        # 日別・総合計用の損益（売買益 + Swap + キャッシュバック）
        df['TotalPL_Daily'] = 0.0
        df.loc[df['IsTrade'], 'TotalPL_Daily'] = df['TradeProfit_Swap']
        df.loc[df['IsCashback'], 'TotalPL_Daily'] = df['CashbackAmount']

        df = df.sort_values('Open Time')
        
        return df
    except Exception as e:
        st.error(f"データ処理エラー: {e}")
        return None

# --- 指標算出関数 ---
def calculate_metrics(df_source):
    # 分析対象: トレード行 または キャッシュバック行
    df_calc = df_source[df_source['IsTrade'] | df_source['IsCashback']].copy()
    
    if len(df_calc) == 0:
        return None

    # 純粋なトレード成績（PFや勝率計算用）
    df_trades = df_calc[df_calc['IsTrade']]
    
    # 総合計（キャッシュバック込み）
    total_net_profit = df_calc['TotalPL_Daily'].sum()
    total_cashback = df_calc['CashbackAmount'].sum()
    
    # トレード指標の計算
    trade_profits = df_trades['TradeProfit_Swap']
    wins = trade_profits[trade_profits > 0]
    losses = trade_profits[trade_profits <= 0]
    
    count = len(trade_profits)
    win_rate = (len(wins) / count * 100) if count > 0 else 0
    
    gross_profit = wins.sum()
    gross_loss = abs(losses.sum())
    pf = (gross_profit / gross_loss) if gross_loss > 0 else float('inf')
    
    avg_win = wins.mean() if len(wins) > 0 else 0
    avg_loss = abs(losses.mean()) if len(losses) > 0 else 0
    risk_reward = (avg_win / avg_loss) if avg_loss > 0 else 0

    # ドローダウン計算（キャッシュバック込みの資産推移で計算）
    cumulative = df_calc.sort_values('Open Time')['TotalPL_Daily'].cumsum()
    running_max = cumulative.cummax()
    drawdown = cumulative - running_max
    max_drawdown_val = abs(drawdown.min())

    return {
        "Total Net Profit": total_net_profit, # CB込み
        "Total Cashback": total_cashback,     # CBのみ
        "Trade Count": count,
        "Win Rate": win_rate,
        "PF": pf,
        "Risk Reward": risk_reward,
        "Max Drawdown": max_drawdown_val
    }

# --- Excel生成関数 ---
def to_excel(df_source, metrics, symbol_df, monthly_cb):
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
        # Sheet 1: サマリー
        pd.DataFrame([metrics]).T.to_excel(writer, sheet_name='Summary', header=False)

        # Sheet 2: 月別キャッシュバック
        if monthly_cb is not None:
            monthly_cb.to_excel(writer, sheet_name='Monthly Cashback')

        # Sheet 3: 通貨ペア別
        if symbol_df is not None:
            symbol_df.to_excel(writer, sheet_name='By Symbol', index=False)

        # Sheet 4: 日別損益 (売買+Swap+CB)
        daily_pl = df_source.groupby('Date')[['TotalPL_Daily', 'TradeProfit_Swap', 'CashbackAmount']].sum().reset_index()
        daily_pl.columns = ['Date', 'Total P/L (incl CB)', 'Trade P/L', 'Cashback']
        daily_pl.to_excel(writer, sheet_name='Daily PL', index=False)

        # Sheet 5: 全履歴
        export_cols = ['Open Time', 'Type', 'Item', 'Size', 'Price', 'Profit', 'Swap', 'Comment', 'IsTrade', 'IsCashback']
        df_source[export_cols].to_excel(writer, sheet_name='All Data', index=False)
        
    return output.getvalue()

# --- メインアプリ ---
st.sidebar.title("📊 設定メニュー")
uploaded_file = st.sidebar.file_uploader("CSVをアップロード", type=['csv'])

if uploaded_file is not None:
    raw_df = process_data(uploaded_file)
    
    if raw_df is not None:
        # 表示対象データ: トレード または キャッシュバック
        target_df = raw_df[raw_df['IsTrade'] | raw_df['IsCashback']].copy()

        # --- サイドバー: フィルタ ---
        # キャッシュバック行には Item(通貨ペア) がない場合が多いので、フィルタ時は注意
        # ここではトレード行にあるItem一覧を取得
        trade_items = raw_df[raw_df['IsTrade']]['Item'].dropna().unique().tolist()
        symbol_list = ['All'] + sorted(trade_items)
        selected_symbol = st.sidebar.selectbox("通貨ペアで絞り込み (CB計算はAll推奨)", symbol_list)

        if selected_symbol != 'All':
            # 通貨ペア選択時は、その通貨ペアのトレード行のみを対象にする
            # (キャッシュバック行には通貨ペア情報がないことが多いので除外されがち)
            analysis_df = target_df[target_df['Item'] == selected_symbol].copy()
            st.title(f"📈 分析: {selected_symbol}")
            st.caption("※通貨ペア指定時は、通貨ペア情報を持たないキャッシュバック行は除外されます。")
        else:
            analysis_df = target_df.copy()
            st.title("📈 分析: ポートフォリオ全体")

        # --- 指標計算 ---
        metrics = calculate_metrics(analysis_df)

        if metrics:
            # --- 月別キャッシュバック集計 ---
            # IsCashbackフラグが立っているものだけを月ごとに集計
            monthly_cb = raw_df[raw_df['IsCashback']].groupby('Month')['CashbackAmount'].sum().reset_index()
            monthly_cb['Month'] = monthly_cb['Month'].astype(str) # 表示用に文字列化

            # --- 通貨ペア別比較 (All時のみ) ---
            symbol_df = None
            if selected_symbol == 'All':
                symbol_metrics_list = []
                for item in trade_items:
                    # その通貨ペアのトレードのみ抽出
                    sub_df = raw_df[(raw_df['IsTrade']) & (raw_df['Item'] == item)]
                    m = calculate_metrics(sub_df)
                    if m:
                        symbol_metrics_list.append({
                            "Symbol": item,
                            "Trade PL": m['Total Net Profit'], # CBなし
                            "PF": m['PF'],
                            "Win Rate": m['Win Rate'],
                            "Trades": m['Trade Count']
                        })
                symbol_df = pd.DataFrame(symbol_metrics_list)

            # --- Excelダウンロード ---
            input_filename_root = os.path.splitext(uploaded_file.name)[0]
            output_filename = f"{input_filename_root}_report_{selected_symbol}.xlsx"
            
            excel_data = to_excel(raw_df, metrics, symbol_df, monthly_cb)

            st.download_button(
                label="📥 分析レポートをExcelでダウンロード",
                data=excel_data,
                file_name=output_filename,
                mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                use_container_width=True
            )
            
            st.divider()

            # --- KPI表示エリア ---
            st.markdown("### 🏆 総合パフォーマンス (CB込み)")
            k1, k2, k3, k4 = st.columns(4)
            k1.metric("純損益 (Total)", f"{metrics['Total Net Profit']:,.0f}", help="売買損益 + Swap + キャッシュバック")
            k2.metric("うちキャッシュバック", f"{metrics['Total Cashback']:,.0f}", delta_color="off")
            k3.metric("最大ドローダウン", f"-{metrics['Max Drawdown']:,.0f}", delta_color="inverse")
            k4.metric("プロフィットファクター", f"{metrics['PF']:.2f}")

            st.divider()

            # --- 月別キャッシュバック表 ---
            if not monthly_cb.empty:
                st.subheader("💰 月間キャッシュバック集計")
                col_cb1, col_cb2 = st.columns([1, 2])
                with col_cb1:
                    st.dataframe(
                        monthly_cb.style.format({"CashbackAmount": "{:,.0f}"}),
                        use_container_width=True,
                        hide_index=True
                    )
                with col_cb2:
                    fig_cb = px.bar(monthly_cb, x='Month', y='CashbackAmount', title="月別推移", text_auto=True)
                    fig_cb.update_layout(height=300)
                    st.plotly_chart(fig_cb, use_container_width=True)
            
            st.divider()

            # --- グラフエリア (日別損益: 売買+Swap+CB) ---
            col_g1, col_g2 = st.columns([2, 1])

            with col_g1:
                st.subheader("資産推移 (売買益 + Swap + CB)")
                # 日次集計
                daily_agg = analysis_df.groupby('Open Time')[['TotalPL_Daily']].sum().reset_index()
                daily_agg = daily_agg.sort_values('Open Time')
                daily_agg['Cumulative'] = daily_agg['TotalPL_Daily'].cumsum()

                fig_equity = go.Figure()
                fig_equity.add_trace(go.Scatter(
                    x=daily_agg['Open Time'], y=daily_agg['Cumulative'],
                    mode='lines', fill='tozeroy', line=dict(color='#00CC96'),
                    name='総合資産'
                ))
                fig_equity.update_layout(height=400, margin=dict(t=30,b=0,l=0,r=0))
                st.plotly_chart(fig_equity, use_container_width=True)

            with col_g2:
                st.subheader("損益内訳")
                # 円グラフなどで構成比を表示しても面白いが、ここではヒストグラム維持
                fig_hist = px.histogram(analysis_df, x="TotalPL_Daily", nbins=30, title="損益分布 (CB含む)")
                fig_hist.update_layout(height=400, showlegend=False)
                st.plotly_chart(fig_hist, use_container_width=True)

            # --- 通貨ペア一覧 ---
            if symbol_df is not None:
                st.divider()
                st.subheader("💱 通貨ペア別トレード成績 (CB除く)")
                st.dataframe(
                    symbol_df.style.format({
                        "Trade PL": "{:,.0f}",
                        "PF": "{:.2f}",
                        "Win Rate": "{:.1f}"
                    }).background_gradient(subset=['Trade PL'], cmap='RdYlGn'),
                    use_container_width=True
                )

    else:
        st.info("左側のサイドバーからCSVファイルをアップロードしてください。")
