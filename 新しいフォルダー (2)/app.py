import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import numpy as np
import io
import os

# ページ設定
st.set_page_config(page_title="高機能トレード分析ツール", layout="wide")

# --- データ処理関数 ---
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

        # 数値データのクリーニング（スペース区切りの数値 '1 518' などを修正）
        cols_to_clean = ['Profit', 'Swap', 'Commission', 'Fee', 'Price', 'Size']
        for col in cols_to_clean:
            if col in df.columns:
                df[col] = df[col].astype(str).str.replace(' ', '').str.replace(',', '')
                df[col] = pd.to_numeric(df[col], errors='coerce').fillna(0)

        # 日付変換と損益計算
        df['Open Time'] = pd.to_datetime(df['Open Time'])
        df['Date'] = df['Open Time'].dt.date
        df['IsTrade'] = ~df['Type'].isin(['balance']) # balance行を除外フラグ
        df['TradeProfit_Swap'] = df['Profit'] + df['Swap'] # 売買損益 + Swap
        df = df.sort_values('Open Time')
        
        return df
    except Exception as e:
        st.error(f"データ処理エラー: {e}")
        return None

# --- 指標算出関数 ---
def calculate_metrics(df_trades):
    if len(df_trades) == 0:
        return None

    profits = df_trades['TradeProfit_Swap']
    wins = profits[profits > 0]
    losses = profits[profits <= 0]
    
    total_pl = profits.sum()
    count = len(profits)
    
    win_rate = (len(wins) / count * 100) if count > 0 else 0
    avg_win = wins.mean() if len(wins) > 0 else 0
    avg_loss = abs(losses.mean()) if len(losses) > 0 else 0
    risk_reward = (avg_win / avg_loss) if avg_loss > 0 else 0
    
    gross_profit = wins.sum()
    gross_loss = abs(losses.sum())
    pf = (gross_profit / gross_loss) if gross_loss > 0 else float('inf')
    
    expectancy = total_pl / count if count > 0 else 0

    # ドローダウン計算
    cumulative = profits.cumsum()
    running_max = cumulative.cummax()
    drawdown = cumulative - running_max
    max_drawdown_val = abs(drawdown.min())

    # SQN計算
    std_dev = profits.std()
    sqn = (expectancy / std_dev * np.sqrt(count)) if std_dev > 0 and count > 0 else 0

    # 連勝・連敗計算
    streak_s = (profits > 0).astype(int)
    streak_groups = streak_s.ne(streak_s.shift()).cumsum()
    streak_counts = streak_s.groupby(streak_groups).count()
    streak_values = streak_s.groupby(streak_groups).first()
    max_wins = streak_counts[streak_values == 1].max() if not streak_counts[streak_values == 1].empty else 0
    max_losses = streak_counts[streak_values == 0].max() if not streak_counts[streak_values == 0].empty else 0

    return {
        "Total PL": total_pl,
        "Count": count,
        "Win Rate": win_rate,
        "PF": pf,
        "Risk Reward": risk_reward,
        "Max Drawdown": max_drawdown_val,
        "Avg Win": avg_win,
        "Avg Loss": avg_loss,
        "Expectancy": expectancy,
        "SQN": sqn,
        "Max Consec Wins": max_wins,
        "Max Consec Losses": max_losses
    }

# --- Excel生成関数 ---
def to_excel(df_trades, metrics, symbol_df):
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
        # Sheet 1: サマリー
        summary_df = pd.DataFrame([metrics]).T
        summary_df.columns = ['Value']
        summary_df.to_excel(writer, sheet_name='Summary')

        # Sheet 2: 通貨ペア別一覧
        if symbol_df is not None:
            symbol_df.to_excel(writer, sheet_name='By Symbol', index=False)

        # Sheet 3: 日別損益
        daily_pl = df_trades.groupby('Date')[['TradeProfit_Swap', 'Profit', 'Swap']].sum().reset_index()
        daily_pl.to_excel(writer, sheet_name='Daily PL', index=False)

        # Sheet 4: 全取引履歴
        export_cols = ['Open Time', 'Type', 'Size', 'Item', 'Price', 'Profit', 'Swap', 'TradeProfit_Swap']
        df_trades[export_cols].to_excel(writer, sheet_name='Trade History', index=False)
        
    return output.getvalue()

# --- メインアプリ処理 ---
st.sidebar.title("📊 設定メニュー")
uploaded_file = st.sidebar.file_uploader("MT4/5のCSVをアップロード", type=['csv'])

if uploaded_file is not None:
    raw_df = process_data(uploaded_file)
    
    if raw_df is not None:
        # トレードとして有効な行（入出金を除く、損益が発生しているもの）
        trades_all = raw_df[raw_df['IsTrade'] & (raw_df['Profit'] != 0)].copy()

        # --- サイドバー: 通貨ペアフィルタ ---
        symbol_list = ['All'] + sorted(trades_all['Item'].unique().tolist())
        selected_symbol = st.sidebar.selectbox("分析する通貨ペアを選択", symbol_list)

        # --- 分析対象データの絞り込み ---
        if selected_symbol != 'All':
            target_df = trades_all[trades_all['Item'] == selected_symbol].copy()
            st.title(f"📈 分析結果: {selected_symbol}")
        else:
            target_df = trades_all.copy()
            st.title("📈 分析結果: ポートフォリオ全体")

        # --- 指標計算実行 ---
        metrics = calculate_metrics(target_df)

        if metrics:
            # --- Excel作成準備（全通貨ペア比較データの作成） ---
            symbol_metrics_list = []
            for item in trades_all['Item'].unique():
                sub_df = trades_all[trades_all['Item'] == item]
                m = calculate_metrics(sub_df)
                if m:
                    symbol_metrics_list.append({
                        "Symbol": item,
                        "Total PL": m['Total PL'],
                        "PF": m['PF'],
                        "Win Rate (%)": m['Win Rate'],
                        "Risk Reward": m['Risk Reward'],
                        "Trades": m['Count'],
                        "Max DD": m['Max Drawdown']
                    })
            df_comparison = pd.DataFrame(symbol_metrics_list)

            # Excelバイナリデータの生成
            excel_data = to_excel(target_df, metrics, df_comparison)
            
            # --- ファイル名の自動生成 ---
            # 例: history.csv -> history_report_All.xlsx
            input_filename_root = os.path.splitext(uploaded_file.name)[0]
            output_filename = f"{input_filename_root}_report_{selected_symbol}.xlsx"

            # --- Excelダウンロードボタン（メイン画面上部に配置・スマホ対応） ---
            st.download_button(
                label="📥 分析レポートをExcelでダウンロード",
                data=excel_data,
                file_name=output_filename,
                mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                use_container_width=True  # 横幅いっぱいに表示して押しやすくする
            )

            st.divider()

            # --- KPI表示エリア 1 (主要指標) ---
            st.markdown("### 🏆 パフォーマンス概要")
            kpi1, kpi2, kpi3, kpi4, kpi5 = st.columns(5)
            
            kpi1.metric("純損益 (Profit+Swap)", f"{metrics['Total PL']:,.0f}", delta_color="normal")
            kpi2.metric("プロフィットファクター", f"{metrics['PF']:.2f}", delta=f"{metrics['PF']-1:.2f}")
            kpi3.metric("勝率", f"{metrics['Win Rate']:.1f}%")
            kpi4.metric("リスクリワード (R/R)", f"{metrics['Risk Reward']:.2f}")
            kpi5.metric("最大ドローダウン", f"-{metrics['Max Drawdown']:,.0f}", delta_color="inverse")

            # --- KPI表示エリア 2 (詳細指標) ---
            st.markdown("### 📊 詳細スコア")
            d1, d2, d3, d4, d5 = st.columns(5)
            d1.metric("期待値 (1トレード平均)", f"{metrics['Expectancy']:,.0f}")
            d2.metric("SQN (品質スコア)", f"{metrics['SQN']:.2f}", help="3.0以上で優秀")
            d3.metric("取引回数", f"{metrics['Count']}回")
            d4.metric("最大連勝", f"{metrics['Max Consec Wins']}回")
            d5.metric("最大連敗", f"{metrics['Max Consec Losses']}回")

            st.divider()

            # --- グラフエリア ---
            col_g1, col_g2 = st.columns([2, 1])

            with col_g1:
                st.subheader("資産推移 (損益曲線)")
                target_df = target_df.sort_values('Open Time')
                target_df['Cumulative'] = target_df['TradeProfit_Swap'].cumsum()
                
                fig_equity = go.Figure()
                fig_equity.add_trace(go.Scatter(
                    x=target_df['Open Time'], y=target_df['Cumulative'],
                    mode='lines', fill='tozeroy', line=dict(color='#00CC96')
                ))
                fig_equity.update_layout(height=400, margin=dict(t=30,b=0,l=0,r=0))
                st.plotly_chart(fig_equity, use_container_width=True)

            with col_g2:
                st.subheader("損益分布")
                fig_hist = px.histogram(target_df, x="TradeProfit_Swap", nbins=30)
                fig_hist.update_layout(height=400, showlegend=False, xaxis_title="損益額")
                st.plotly_chart(fig_hist, use_container_width=True)

            # --- 通貨ペア別テーブル (All選択時のみ表示) ---
            if selected_symbol == 'All':
                st.divider()
                st.subheader("💱 通貨ペア別 成績比較")
                st.dataframe(
                    df_comparison.style.format({
                        "Total PL": "{:,.0f}",
                        "PF": "{:.2f}",
                        "Win Rate (%)": "{:.1f}",
                        "Risk Reward": "{:.2f}",
                        "Max DD": "{:,.0f}"
                    }).background_gradient(subset=['Total PL', 'PF'], cmap='RdYlGn'),
                    use_container_width=True
                )
    else:
        st.info("左側のサイドバーからCSVファイルをアップロードしてください。")
