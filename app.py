import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import numpy as np
import io
import os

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

        # 日付処理
        df['Open Time'] = pd.to_datetime(df['Open Time'])
        df['Date'] = df['Open Time'].dt.date
        df['Month'] = df['Open Time'].dt.to_period('M')

        if 'Comment' not in df.columns:
            df['Comment'] = ""
        df['Comment'] = df['Comment'].fillna("").astype(str)

        # フラグ付与
        df['IsTrade'] = df['Type'].isin(['buy', 'sell'])

        # キャッシュバック判定
        exclude_keywords = ['deposit', 'transfer', 'initial', 'withdrawal']
        condition_balance = df['Type'] == 'balance'
        condition_not_excluded = ~df['Comment'].str.lower().str.contains('|'.join(exclude_keywords))
        df['IsCashback'] = condition_balance & condition_not_excluded & (df['Profit'] != 0)

        # 計算用カラム
        # 1. トレード損益 (CB抜き)
        df['TradeProfit_Swap'] = 0.0
        df.loc[df['IsTrade'], 'TradeProfit_Swap'] = df['Profit'] + df['Swap']

        # 2. キャッシュバック額
        df['CashbackAmount'] = 0.0
        df.loc[df['IsCashback'], 'CashbackAmount'] = df['Profit']

        # 3. 総合計 (CB込み)
        df['TotalPL_Daily'] = 0.0
        df.loc[df['IsTrade'], 'TotalPL_Daily'] = df['TradeProfit_Swap']
        df.loc[df['IsCashback'], 'TotalPL_Daily'] = df['CashbackAmount']

        df = df.sort_values('Open Time')
        
        return df
    except Exception as e:
        st.error(f"データ処理エラー: {e}")
        return None

# --- 指標算出関数 ---
def calculate_metrics(df_calc, is_overall=False):
    """
    is_overall=True の場合、キャッシュバックを含めた計算を行う
    is_overall=False の場合、トレード損益のみで計算を行う（通貨ペア別など）
    """
    if len(df_calc) == 0:
        return None

    # トレード行のみ抽出（勝率やR/R計算用）
    df_trades = df_calc[df_calc['IsTrade']]
    
    # 基本数値
    trade_pl = df_trades['TradeProfit_Swap'].sum()  # 純粋なトレード損益
    cashback = df_calc['CashbackAmount'].sum() if is_overall else 0
    total_net_pl = trade_pl + cashback            # 総合計

    # 勝率・PF・R/R計算
    profits = df_trades['TradeProfit_Swap']
    wins = profits[profits > 0]
    losses = profits[profits <= 0]
    
    count = len(profits)
    win_rate = (len(wins) / count * 100) if count > 0 else 0
    
    avg_win = wins.mean() if len(wins) > 0 else 0
    avg_loss = abs(losses.mean()) if len(losses) > 0 else 0
    risk_reward = (avg_win / avg_loss) if avg_loss > 0 else 0
    
    gross_profit = wins.sum()
    gross_loss = abs(losses.sum())
    pf = (gross_profit / gross_loss) if gross_loss > 0 else float('inf')

    # ドローダウン
    # 全体の場合はCB込みの資産推移、通貨別の場合はトレード損益のみの推移
    target_col = 'TotalPL_Daily' if is_overall else 'TradeProfit_Swap'
    cumulative = df_calc.sort_values('Open Time')[target_col].cumsum()
    running_max = cumulative.cummax()
    drawdown = cumulative - running_max
    max_drawdown_val = abs(drawdown.min())

    # 期待値
    expectancy = trade_pl / count if count > 0 else 0

    return {
        "Total Net PL": total_net_pl,   # 総合計(CB込)
        "Trade PL": trade_pl,           # トレード損益(CB抜)
        "Cashback": cashback,           # CBのみ
        "Count": count,
        "Win Rate": win_rate,
        "PF": pf,
        "Risk Reward": risk_reward,
        "Max Drawdown": max_drawdown_val,
        "Expectancy": expectancy
    }

# --- Excel生成関数 ---
def to_excel(df_source, overall_metrics, symbol_df, monthly_cb):
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
        # Sheet 1: 全体サマリー
        pd.DataFrame([overall_metrics]).T.to_excel(writer, sheet_name='Overall Summary', header=False)

        # Sheet 2: 通貨ペア別詳細
        if symbol_df is not None:
            symbol_df.to_excel(writer, sheet_name='By Symbol', index=False)

        # Sheet 3: 月別キャッシュバック
        if monthly_cb is not None:
            monthly_cb.to_excel(writer, sheet_name='Monthly Cashback', index=False)

        # Sheet 4: 全履歴
        export_cols = ['Open Time', 'Type', 'Item', 'Size', 'Price', 'Profit', 'Swap', 'TradeProfit_Swap', 'IsCashback']
        df_source[export_cols].to_excel(writer, sheet_name='All Data', index=False)
        
    return output.getvalue()

# --- メインアプリ ---
st.title("📊 トレード分析レポート")

# ファイルアップロード（メインエリア上部）
uploaded_file = st.file_uploader("CSVファイルをアップロードしてください (MT4/MT5)", type=['csv'])

if uploaded_file is not None:
    # 1. データ処理
    raw_df = process_data(uploaded_file)
    
    if raw_df is not None:
        # 分析対象データ（トレード or CB）
        target_df = raw_df[raw_df['IsTrade'] | raw_df['IsCashback']].copy()

        # -------------------------------------------
        # 1. 全体分析 (Overall)
        # -------------------------------------------
        overall_metrics = calculate_metrics(target_df, is_overall=True)

        # 通貨ペア別データの事前計算（Excel用にも使うため）
        trade_items = raw_df[raw_df['IsTrade']]['Item'].dropna().unique().tolist()
        symbol_data_list = []
        for item in trade_items:
            sub_df = raw_df[(raw_df['IsTrade']) & (raw_df['Item'] == item)]
            m = calculate_metrics(sub_df, is_overall=False) # CBなしで計算
            if m:
                symbol_data_list.append({
                    "通貨ペア": item,
                    "トレード損益": m['Trade PL'], # CB抜き
                    "PF": m['PF'],
                    "勝率(%)": m['Win Rate'],
                    "R/R": m['Risk Reward'],
                    "取引数": m['Count'],
                    "最大DD": m['Max Drawdown'],
                    "期待値": m['Expectancy']
                })
        df_symbol = pd.DataFrame(symbol_data_list)

        # 月別キャッシュバック
        monthly_cb = raw_df[raw_df['IsCashback']].groupby('Month')['CashbackAmount'].sum().reset_index()
        monthly_cb['Month'] = monthly_cb['Month'].astype(str)

        # --- Excelダウンロードボタン ---
        input_filename_root = os.path.splitext(uploaded_file.name)[0]
        output_filename = f"{input_filename_root}_report_FULL.xlsx"
        
        excel_data = to_excel(raw_df, overall_metrics, df_symbol, monthly_cb)

        st.download_button(
            label="📥 完全版レポートをExcelでダウンロード",
            data=excel_data,
            file_name=output_filename,
            mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            use_container_width=True
        )

        st.markdown("---")

        # =========================================================
        # SECTION 1: 全体成績 (Overall Portfolio)
        # =========================================================
        st.header("1. 全体成績 (Overall)")
        
        # 主要KPI
        k1, k2, k3, k4 = st.columns(4)
        k1.metric("総合計損益 (CB込)", f"{overall_metrics['Total Net PL']:,.0f}", help="トレード損益 + キャッシュバック")
        k2.metric("トレード損益 (CB抜)", f"{overall_metrics['Trade PL']:,.0f}", delta_color="off", help="売買損益 + Swap")
        k3.metric("キャッシュバック計", f"{overall_metrics['Cashback']:,.0f}", delta_color="off")
        k4.metric("最大ドローダウン", f"-{overall_metrics['Max Drawdown']:,.0f}", delta_color="inverse")

        # 効率性KPI
        d1, d2, d3, d4 = st.columns(4)
        d1.metric("プロフィットファクター", f"{overall_metrics['PF']:.2f}", delta=f"{overall_metrics['PF']-1:.2f}")
        d2.metric("勝率", f"{overall_metrics['Win Rate']:.1f}%")
        d3.metric("リスクリワード (R/R)", f"{overall_metrics['Risk Reward']:.2f}")
        d4.metric("総取引回数", f"{overall_metrics['Count']}回")

        # 資産推移グラフ
        st.subheader("資産推移 (キャッシュバック込み)")
        daily_agg = target_df.groupby('Open Time')[['TotalPL_Daily']].sum().reset_index().sort_values('Open Time')
        daily_agg['Cumulative'] = daily_agg['TotalPL_Daily'].cumsum()
        
        fig_equity = go.Figure()
        fig_equity.add_trace(go.Scatter(
            x=daily_agg['Open Time'], y=daily_agg['Cumulative'],
            mode='lines', fill='tozeroy', line=dict(color='#00CC96'), name='資産'
        ))
        fig_equity.update_layout(height=350, margin=dict(t=20,b=20,l=20,r=20))
        st.plotly_chart(fig_equity, use_container_width=True)

        # キャッシュバック推移
        if not monthly_cb.empty:
            st.subheader("月別キャッシュバック")
            col_cb1, col_cb2 = st.columns([1, 2])
            with col_cb1:
                st.dataframe(monthly_cb.style.format({"CashbackAmount": "{:,.0f}"}), use_container_width=True, hide_index=True)
            with col_cb2:
                fig_cb = px.bar(monthly_cb, x='Month', y='CashbackAmount', text_auto=True)
                fig_cb.update_layout(height=250, margin=dict(t=20,b=20,l=20,r=20))
                st.plotly_chart(fig_cb, use_container_width=True)

        st.markdown("---")

        # =========================================================
        # SECTION 2: 通貨ペア別成績 (By Symbol)
        # =========================================================
        st.header("2. 通貨ペア別成績 (By Symbol)")
        st.caption("※ここは純粋なトレード成績（CB抜き）で計算されています。")

        # 一覧テーブル
        st.dataframe(
            df_symbol.style.format({
                "トレード損益": "{:,.0f}",
                "PF": "{:.2f}",
                "勝率(%)": "{:.1f}",
                "R/R": "{:.2f}",
                "最大DD": "{:,.0f}",
                "期待値": "{:,.0f}"
            }).background_gradient(subset=['トレード損益', 'PF'], cmap='RdYlGn'),
            use_container_width=True,
            height=500
        )

        # グラフで比較
        st.subheader("通貨別損益比較")
        fig_symbol = px.bar(df_symbol, x='通貨ペア', y='トレード損益', 
                            color='トレード損益', color_continuous_scale='RdYlGn',
                            text_auto='.2s')
        st.plotly_chart(fig_symbol, use_container_width=True)

    else:
        st.warning("有効なデータが見つかりませんでした。CSVの内容を確認してください。")

else:
    st.info("👆 上のボックスからCSVファイルをアップロードしてください。")
