import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import numpy as np
import io
import os
import re

# ページ設定
st.set_page_config(page_title="トレード分析レポート", layout="wide")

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

        # 数値クリーニング
        cols_to_clean = ['Profit', 'Swap', 'Commission', 'Fee', 'Price', 'Size']
        for col in cols_to_clean:
            if col in df.columns:
                df[col] = df[col].astype(str).str.replace(' ', '').str.replace(',', '')
                df[col] = pd.to_numeric(df[col], errors='coerce').fillna(0)

        # 日付処理（タイムゾーン削除）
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

        exclude_keywords = ['deposit', 'transfer', 'initial', 'withdrawal']
        condition_balance = df['Type'] == 'balance'
        condition_not_excluded = ~df['Comment'].str.lower().str.contains('|'.join(exclude_keywords))
        df['IsCashback'] = condition_balance & condition_not_excluded & (df['Profit'] != 0)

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
    trade_pl = df_trades['TradeProfit_Swap'].sum()
    cashback = df_calc['CashbackAmount'].sum() if is_overall else 0
    total_net_pl = trade_pl + cashback

    profits = df_trades['TradeProfit_Swap']
    wins = profits[profits > 0]
    losses = profits[profits <= 0]
    
    count = len(profits)
    win_rate = (len(wins) / count * 100) if count > 0 else 0
    
    gross_profit = wins.sum()
    gross_loss = abs(losses.sum())
    pf = (gross_profit / gross_loss) if gross_loss > 0 else 0 # inf回避
    
    avg_win = wins.mean() if len(wins) > 0 else 0
    avg_loss = abs(losses.mean()) if len(losses) > 0 else 0
    risk_reward = (avg_win / avg_loss) if avg_loss > 0 else 0

    target_col = 'TotalPL_Daily' if is_overall else 'TradeProfit_Swap'
    cumulative = df_calc.sort_values('Open Time')[target_col].cumsum()
    running_max = cumulative.cummax()
    drawdown = cumulative - running_max
    max_drawdown_val = abs(drawdown.min())
    
    expectancy = trade_pl / count if count > 0 else 0

    return {
        "Total Net PL": total_net_pl,
        "Trade PL": trade_pl,
        "Cashback": cashback,
        "Count": count,
        "Win Rate": win_rate,
        "PF": pf,
        "RR": risk_reward,
        "Max DD": max_drawdown_val,
        "Expectancy": expectancy
    }

# --- Excel生成関数 (openpyxl使用・キャッシュなし) ---
def generate_excel(df_source, overall_metrics, symbol_data_list, monthly_cb_data):
    # バッファを作成
    output = io.BytesIO()
    
    # engine='openpyxl' を明示的に指定
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        
        # 1. Summary
        # 辞書の値を安全な型に変換
        safe_metrics = {}
        for k, v in overall_metrics.items():
            if isinstance(v, float) and (np.isinf(v) or np.isnan(v)):
                safe_metrics[k] = 0
            else:
                safe_metrics[k] = v
        pd.DataFrame([safe_metrics]).T.to_excel(writer, sheet_name='Summary', header=False)

        # 2. By Symbol
        df_symbol = pd.DataFrame(symbol_data_list).replace([np.inf, -np.inf], 0).fillna(0)
        df_symbol.to_excel(writer, sheet_name='By Symbol', index=False)

        # 3. Monthly CB
        df_monthly = pd.DataFrame(monthly_cb_data)
        if not df_monthly.empty:
            df_monthly.to_excel(writer, sheet_name='Monthly Cashback', index=False)

        # 4. All Data
        export_cols = ['Open Time', 'Type', 'Item', 'Size', 'Price', 'Profit', 'Swap', 'TradeProfit_Swap', 'IsCashback']
        df_export = df_source[export_cols].copy()
        
        # 日付を文字列に
        df_export['Open Time'] = df_export['Open Time'].astype(str)
        # Booleanを数値に
        df_export['IsCashback'] = df_export['IsCashback'].astype(int)
        
        df_export.replace([np.inf, -np.inf], 0).fillna(0).to_excel(writer, sheet_name='All Data', index=False)
        
    # バッファのポインタを先頭に戻す
    output.seek(0)
    return output.getvalue()

# --- メインアプリ ---
st.title("📊 トレード分析レポート")

uploaded_file = st.file_uploader("CSVファイルをアップロード", type=['csv'])

if uploaded_file is not None:
    raw_df = process_data(uploaded_file)
    
    if raw_df is not None:
        target_df = raw_df[raw_df['IsTrade'] | raw_df['IsCashback']].copy()
        
        # 指標計算
        overall_metrics = calculate_metrics(target_df, is_overall=True)

        # 通貨ペア別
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
                    "Max DD": m['Max DD'],
                    "Expectancy": m['Expectancy']
                })
        
        # 月別CB
        monthly_cb = raw_df[raw_df['IsCashback']].groupby('Month')['CashbackAmount'].sum().reset_index()
        monthly_cb['Month'] = monthly_cb['Month'].astype(str)
        monthly_cb_data = monthly_cb.to_dict('records')

        # --- ダウンロードボタンエリア ---
        st.write("### 📥 レポートのダウンロード")
        col_dl1, col_dl2 = st.columns(2)

        # Excelダウンロード
        try:
            excel_data = generate_excel(raw_df, overall_metrics, symbol_data_list, monthly_cb_data)
            
            # 安全なファイル名
            safe_name = "analysis_result" # 一旦固定名にする（日本語回避の最終手段）
            
            with col_dl1:
                st.download_button(
                    label="Excel形式 (.xlsx)",
                    data=excel_data,
                    file_name=f"{safe_name}.xlsx",
                    mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    use_container_width=True
                )
        except Exception as e:
            st.error(f"Excel生成エラー: {e}")

        # CSVダウンロード（予備）
        with col_dl2:
            csv_data = raw_df.to_csv(index=False).encode('utf-8')
            st.download_button(
                label="CSV形式 (バックアップ)",
                data=csv_data,
                file_name="trade_data_backup.csv",
                mime='text/csv',
                use_container_width=True
            )

        st.markdown("---")

        # --- 表示エリア ---
        st.header("1. 全体成績 (Overall)")
        k1, k2, k3, k4 = st.columns(4)
        k1.metric("総合計損益 (CB込)", f"{overall_metrics['Total Net PL']:,.0f}")
        k2.metric("トレード損益 (CB抜)", f"{overall_metrics['Trade PL']:,.0f}", delta_color="off")
        k3.metric("キャッシュバック", f"{overall_metrics['Cashback']:,.0f}", delta_color="off")
        k4.metric("最大ドローダウン", f"-{overall_metrics['Max DD']:,.0f}", delta_color="inverse")

        d1, d2, d3, d4 = st.columns(4)
        d1.metric("PF", f"{overall_metrics['PF']:.2f}")
        d2.metric("勝率", f"{overall_metrics['Win Rate']:.1f}%")
        d3.metric("R/R", f"{overall_metrics['RR']:.2f}")
        d4.metric("回数", f"{overall_metrics['Count']}回")

        st.subheader("資産推移 (CB込み)")
        daily_agg = target_df.groupby('Open Time')[['TotalPL_Daily']].sum().reset_index().sort_values('Open Time')
        daily_agg['Cumulative'] = daily_agg['TotalPL_Daily'].cumsum()
        fig_equity = go.Figure(go.Scatter(x=daily_agg['Open Time'], y=daily_agg['Cumulative'], fill='tozeroy', line=dict(color='#00CC96')))
        fig_equity.update_layout(height=350, margin=dict(t=20,b=20,l=20,r=20))
        st.plotly_chart(fig_equity, use_container_width=True)

        if not monthly_cb.empty:
            st.subheader("月別キャッシュバック")
            col_cb1, col_cb2 = st.columns([1, 2])
            with col_cb1:
                st.dataframe(monthly_cb.style.format({"CashbackAmount": "{:,.0f}"}), use_container_width=True, hide_index=True)
            with col_cb2:
                st.plotly_chart(px.bar(monthly_cb, x='Month', y='CashbackAmount', text_auto=True).update_layout(height=250), use_container_width=True)

        st.markdown("---")
        st.header("2. 通貨ペア別成績 (CB抜き)")
        df_symbol = pd.DataFrame(symbol_data_list)
        st.dataframe(df_symbol.style.format({"Trade PL": "{:,.0f}", "PF": "{:.2f}", "Win Rate": "{:.1f}", "RR": "{:.2f}", "Max DD": "{:,.0f}", "Expectancy": "{:,.0f}"}).background_gradient(subset=['Trade PL'], cmap='RdYlGn'), use_container_width=True)

    else:
        st.warning("CSVを確認してください")
