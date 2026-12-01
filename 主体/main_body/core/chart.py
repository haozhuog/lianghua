"""
K线图 - SVG 绘制（蜡烛 + MA5/MA10/MA20 均线 + 黑底白字）
标注：数据最后日期、最新价格
"""
import html as _html

import pandas as pd


def _esc(text):
    """SVG 文本转义（代码/名称来自 CSV，可能含 & < >）"""
    return _html.escape(str(text if text is not None else ""), quote=False)


def make_kline_html(df, code, name, days=30, slim=False):
    df = df.copy()
    df["日期"] = pd.to_datetime(df["日期"])
    df = df.sort_values("日期").reset_index(drop=True)
    df = df[df["日期"].dt.day_of_week < 5].reset_index(drop=True)

    df["MA5"] = df["收盘"].rolling(5).mean()
    df["MA10"] = df["收盘"].rolling(10).mean()
    df["MA20"] = df["收盘"].rolling(20).mean()

    df_plot = df.tail(days).reset_index(drop=True)
    if len(df_plot) < 2:
        return ""

    # ===== 尺寸放大 =====
    W, H = 900, 360
    pad_top, pad_bottom = 45, 40
    pad_left, pad_right = 15, 90
    chart_h = H - pad_top - pad_bottom
    chart_w = W - pad_left - pad_right

    price_max = pd.concat([df_plot["最高"], df_plot["MA5"], df_plot["MA10"], df_plot["MA20"]]).max(skipna=True)
    price_min = pd.concat([df_plot["最低"], df_plot["MA5"], df_plot["MA10"], df_plot["MA20"]]).min(skipna=True)
    price_max = price_max if pd.notna(price_max) else df_plot["最高"].max(skipna=True)
    price_min = price_min if pd.notna(price_min) else df_plot["最低"].min(skipna=True)
    price_range = price_max - price_min
    if price_range <= 0:
        price_range = 1

    def y_of(p):
        if pd.isna(p):
            return None
        return pad_top + (price_max - p) / price_range * chart_h

    def x_of(i):
        n = len(df_plot)
        return pad_left + (i + 0.5) * (chart_w / n)

    candle_w = max(chart_w / len(df_plot) * 0.6, 4)

    svg = []
    svg.append(
        f'<svg width="100%" height="{H}" viewBox="0 0 {W} {H}" '
        f'style="background:#000000;border:1px solid #333;border-radius:6px;'
        f'display:block;margin:6px 0;" '
        f'xmlns="http://www.w3.org/2000/svg" preserveAspectRatio="none">'
    )

    # 网格线（slim 模式跳过）
    if not slim:
        for k in range(1, 5):
            gy = pad_top + chart_h * k / 5
            svg.append(
                f'<line x1="{pad_left}" y1="{gy:.1f}" x2="{W-pad_right}" y2="{gy:.1f}" '
                f'stroke="#333333" stroke-width="0.5" stroke-dasharray="3,3"/>'
            )

    # ===== 蜡烛 =====
    for i, row in df_plot.iterrows():
        o, h, l, c = row["开盘"], row["最高"], row["最低"], row["收盘"]
        if pd.isna(o) or pd.isna(h) or pd.isna(l) or pd.isna(c):
            continue

        cx = x_of(i)
        y_o, y_h, y_l, y_c = y_of(o), y_of(h), y_of(l), y_of(c)
        body_top = min(y_o, y_c)
        body_h = max(abs(y_c - y_o), 1)

        color = "#ff4040" if c >= o else "#00e676"

        if slim:
            # 一条线画整根影线（high 到 low），实体覆盖中间
            svg.append(
                f'<line x1="{int(cx)}" y1="{int(y_h)}" x2="{int(cx)}" y2="{int(y_l)}" '
                f'stroke="{color}" stroke-width="1.5"/>'
            )
            svg.append(
                f'<rect x="{int(cx-candle_w/2)}" y="{int(body_top)}" '
                f'width="{int(candle_w)}" height="{int(body_h)}" fill="{color}"/>'
            )
        else:
            svg.append(
                f'<line x1="{cx:.1f}" y1="{y_h:.1f}" x2="{cx:.1f}" y2="{body_top:.1f}" '
                f'stroke="{color}" stroke-width="1.5"/>'
            )
            svg.append(
                f'<rect x="{cx - candle_w/2:.1f}" y="{body_top:.1f}" '
                f'width="{candle_w:.1f}" height="{body_h:.1f}" fill="{color}"/>'
            )
            svg.append(
                f'<line x1="{cx:.1f}" y1="{body_top + body_h:.1f}" x2="{cx:.1f}" y2="{y_l:.1f}" '
                f'stroke="{color}" stroke-width="1.5"/>'
            )

    # ===== 均线 =====
    def draw_ma(col, color):
        points = []
        for i, val in enumerate(df_plot[col]):
            if pd.notna(val):
                points.append(f"{x_of(i):.1f},{y_of(val):.1f}")
        if len(points) >= 2:
            svg.append(
                f'<polyline points="{" ".join(points)}" fill="none" '
                f'stroke="{color}" stroke-width="1.8"/>'
            )

    draw_ma("MA5", "#ffeb3b")
    draw_ma("MA10", "#40c4ff")
    draw_ma("MA20", "#e040fb")

    # ===== 顶部图例 =====
    legend_y = 20
    svg.append(f'<text x="15" y="{legend_y}" fill="#ffeb3b" font-size="14" font-weight="bold" font-family="sans-serif">MA5</text>')
    svg.append(f'<text x="65" y="{legend_y}" fill="#40c4ff" font-size="14" font-weight="bold" font-family="sans-serif">MA10</text>')
    svg.append(f'<text x="130" y="{legend_y}" fill="#e040fb" font-size="14" font-weight="bold" font-family="sans-serif">MA20</text>')

    # 名称 + 代码（右上）：name 之前完全没用上，图里只有代码，看图分不清标的（E-63）
    code_s = str(code or "").strip()
    label = _esc(code_s)
    if name:
        nm = str(name).strip()
        if nm and nm != code_s:
            if len(nm) > 10:
                nm = nm[:10] + "…"
            label = f"{_esc(nm)} {label}" if label else _esc(nm)
    svg.append(f'<text x="{W-15}" y="{legend_y}" fill="#ffffff" font-size="14" font-weight="bold" text-anchor="end" font-family="sans-serif">{label}</text>')

    # ===== 数据最后日期（左上第二行）=====
    last_date = df_plot["日期"].iloc[-1].strftime("%Y-%m-%d")
    svg.append(f'<text x="15" y="{legend_y + 20}" fill="#ffcc00" font-size="13" font-weight="bold" font-family="sans-serif">数据截止: {last_date}</text>')

    # ===== 右侧价格标注 =====
    svg.append(f'<text x="{W-8}" y="{pad_top+5}" fill="#ffffff" font-size="12" font-weight="bold" text-anchor="end" font-family="sans-serif">{price_max:.3f}</text>')
    svg.append(f'<text x="{W-8}" y="{H-pad_bottom+15}" fill="#ffffff" font-size="12" font-weight="bold" text-anchor="end" font-family="sans-serif">{price_min:.3f}</text>')

    # 底部日期范围
    first_date = df_plot["日期"].iloc[0].strftime("%Y-%m-%d")
    svg.append(f'<text x="{pad_left}" y="{H-8}" fill="#888" font-size="11" font-family="sans-serif">{first_date}</text>')
    svg.append(f'<text x="{W-pad_right}" y="{H-8}" fill="#888" font-size="11" text-anchor="end" font-family="sans-serif">{last_date}</text>')

    svg.append('</svg>')

    return "".join(svg)
