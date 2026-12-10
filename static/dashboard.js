"use strict";

(() => {
  const el = (id) => document.getElementById(id);
  const number = new Intl.NumberFormat("ja-JP");
  const jst = (options) => new Intl.DateTimeFormat("ja-JP", { timeZone: "Asia/Tokyo", ...options });
  const calendar = jst({ year: "numeric", month: "long", day: "numeric", weekday: "short" });
  const shortDate = jst({ year: "numeric", month: "2-digit", day: "2-digit" });
  const monthDay = jst({ month: "numeric", day: "numeric" });
  const shortTime = jst({ hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  const fullTime = jst({ hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });
  const text = (id, value) => { el(id).textContent = value; };
  const rpText = (value) => Number.isFinite(value) ? number.format(value) : "—";
  const signed = (value) => value > 0 ? "+" + rpText(value) : rpText(value);
  const parsedDate = (value) => {
    if (!value) return null;
    const result = new Date(value);
    return Number.isNaN(result.getTime()) ? null : result;
  };
  const tierColors = [
    [/rookie|ルーキー/i, "#d1b191"], [/bronze|ブロンズ/i, "#e7ac83"],
    [/silver|シルバー/i, "#d1dae6"], [/gold|ゴールド/i, "#ecc66c"],
    [/platinum|プラチナ/i, "#83dacf"], [/diamond|ダイヤ/i, "#82bbff"],
    [/master|マスター/i, "#ca9af3"], [/predator|プレデター/i, "#ff8a81"]
  ];
  const tierColor = (label) => tierColors.find(([pattern]) => pattern.test(label || ""))?.[1] || "";
  const rankText = (label) => (label || "未記録").replace(/\s([1-4])$/, (_, n) => " " + ["", "I", "II", "III", "IV"][Number(n)]);
  let histories = { history: [], change_history: [] };
  let historyMode = "change_history", page = 0;
  let chartDays = "1", chartLoaded = false;
  let chart = null, chartPoints = [], chartPointKey = "", selected = -1;
  let busy = false, loaded = false;
  const pageSize = 8;
  const refreshButton = el("refresh-button");

  function setDelta(node, value, unit = "") {
    node.textContent = Number.isFinite(value) ? signed(value) + unit : "—";
    node.classList.remove("positive", "negative", "neutral");
    node.classList.add(value > 0 ? "positive" : value < 0 ? "negative" : "neutral");
  }

  function setStatus(state, message = "") {
    const labels = { fresh: "取得正常", stale: "更新待ち", empty: "記録待ち", error: "取得エラー", unknown: "取得状況不明" };
    el("sync").dataset.state = state;
    text("sync-text", labels[state] || labels.empty);
    el("sync").title = message;
    const showNotice = ["error", "stale"].includes(state) && Boolean(message);
    el("notice").hidden = !showNotice;
    el("notice").dataset.state = state;
    el("notice").textContent = showNotice ? message : "";
  }

  function renderHistory() {
    const body = el("history-body");
    const history = histories[historyMode];
    const pages = Math.max(1, Math.ceil(history.length / pageSize));
    page = Math.min(page, pages - 1);
    const offset = page * pageSize, rows = history.slice(offset, offset + pageSize);
    body.replaceChildren();
    if (!rows.length) {
      const td = body.insertRow().insertCell();
      td.className = "table-empty"; td.colSpan = 4;
      td.textContent = historyMode === "change_history" ? "RPの変動記録がありません" : "まだ戦績の記録がありません。";
    }
    for (const item of rows) {
      const tr = body.insertRow(), dateCell = tr.insertCell(), date = parsedDate(item.recorded_at);
      if (date) {
        const time = document.createElement("time"), day = document.createElement("span");
        day.className = "table-date"; day.textContent = shortDate.format(date);
        time.dateTime = item.recorded_at; time.append(day, fullTime.format(date)); dateCell.append(time);
      } else dateCell.textContent = "—";
      const label = document.createElement("span");
      label.className = "rank-cell";
      label.style.color = tierColor(item.rank_label);
      const diamond = document.createElement("i"); diamond.setAttribute("aria-hidden", "true");
      label.append(diamond, rankText(item.rank_label));
      tr.insertCell().append(label);
      const rpCell = tr.insertCell(); rpCell.className = "align-end table-num"; rpCell.textContent = rpText(item.rp);
      const diffCell = tr.insertCell(); diffCell.className = "align-end table-num"; setDelta(diffCell, item.delta);
      if (!Number.isFinite(item.delta)) diffCell.title = "前の記録がありません";
    }
    text("history-range", history.length ? (offset + 1) + "–" + (offset + rows.length) + " / " + history.length + " 件" : "0 件");
    el("paging").hidden = pages <= 1;
    el("history-prev").disabled = page === 0; el("history-next").disabled = page === pages - 1;
    text("page-caption", (page + 1) + " / " + pages);
  }

  const crosshair = {
    id: "pointGuide",
    beforeDatasetsDraw(instance) {
      const active = instance.tooltip?.getActiveElements();
      if (!active?.length) return;
      const { ctx, chartArea } = instance, x = active[0].element.x;
      ctx.save(); ctx.strokeStyle = "#d77d7d88"; ctx.lineWidth = 1; ctx.setLineDash([4, 4]);
      ctx.beginPath(); ctx.moveTo(x, chartArea.top); ctx.lineTo(x, chartArea.bottom); ctx.stroke(); ctx.restore();
    }
  };

  function showChartMessage(message) {
    el("chart").hidden = true;
    const empty = el("chart-empty");
    if (empty.textContent !== message) empty.textContent = message;
    empty.hidden = false;
  }

  function formatTimestamp(value) {
    const stamp = new Date(value);
    return shortDate.format(stamp) + " " + fullTime.format(stamp) + " JST";
  }

  function renderChart(points) {
    const converted = points.map((p) => ({ x: parsedDate(p.recorded_at)?.getTime(), y: p.rp }))
      .filter((p) => Number.isFinite(p.x) && Number.isFinite(p.y));
    const key = JSON.stringify(converted);
    if (chart && key === chartPointKey) return;
    chartPoints = converted;
    chartPointKey = key;
    selected = -1;
    text("chart-reader", "");
    if (chart) { chart.destroy(); chart = null; }
    if (!chartPoints.length) {
      showChartMessage(chartDays === "1" ? "本日の記録がまだありません。" : "選択した期間の記録がありません。");
      return;
    }
    if (!window.Chart) {
      showChartMessage("グラフを表示できません。");
      return;
    }
    const canvas = el("chart");
    canvas.hidden = false; el("chart-empty").hidden = true;
    const first = chartPoints[0].x, last = chartPoints[chartPoints.length - 1].x;
    const spansDays = shortDate.format(first) !== shortDate.format(last);
    const timeLabel = last - first < 120000 ? fullTime : shortTime;
    // A single sample (or samples saved in the same second) still has a visible time axis.
    const timeRange = first === last ? { min: first - 60000, max: last + 60000 } : { min: first, max: last };
    const scores = chartPoints.map((p) => p.y);
    const low = scores.reduce((a, b) => Math.min(a, b)), high = scores.reduce((a, b) => Math.max(a, b));
    const margin = Math.max(2, Math.ceil((high - low) * .15));
    chart = new Chart(canvas, {
      type: "line", plugins: [crosshair],
      data: { datasets: [{
        label: "RP", data: chartPoints, parsing: false, borderColor: "#f15b5e", borderWidth: 2.5,
        fill: true, tension: 0, pointBackgroundColor: "#f46a6c", pointBorderColor: "#1c1f27",
        pointBorderWidth: 1.5, pointRadius: chartPoints.length > 36 ? 0 : 3.5, pointHitRadius: 8,
        pointHoverRadius: 5, pointHoverBackgroundColor: "#fff", pointHoverBorderColor: "#ef4444",
        backgroundColor(context) {
          const { chartArea, ctx } = context.chart;
          if (!chartArea) return "#ef444423";
          const gradient = ctx.createLinearGradient(0, chartArea.top, 0, chartArea.bottom);
          gradient.addColorStop(0, "rgba(239,68,68,.30)"); gradient.addColorStop(1, "rgba(239,68,68,.015)");
          return gradient;
        }
      }] },
      options: {
        responsive: true, maintainAspectRatio: false, animation: false,
        interaction: { intersect: false, mode: "nearest", axis: "x" },
        layout: { padding: { left: 0, right: 5, bottom: 0, top: 5 } },
        scales: {
          x: { type: "linear", ...timeRange, grid: { display: false }, border: { display: false },
            afterBuildTicks(scale) {
              const times = [...new Set(chartPoints.map((point) => point.x))];
              // 取得が短時間に集中しても時刻が重ならないよう、両端のラベルの幅を先に確保。
              const slots = Math.min(7, Math.max(2, Math.floor((canvas.parentElement.clientWidth - 64) / 68)));
              const minGap = (last - first) / (slots - 1);
              const ticks = [first];
              const lastDay = spansDays ? monthDay.format(last) : null;
              let previousDay = spansDays ? monthDay.format(first) : null;
              for (const time of times.slice(1, -1)) {
                if (time - ticks[ticks.length - 1] < minGap || last - time < minGap) continue;
                if (spansDays) {
                  const day = monthDay.format(time);
                  if (day === previousDay || day === lastDay) continue;
                  previousDay = day;
                }
                ticks.push(time);
              }
              if (last !== first) ticks.push(last);
              scale.ticks = ticks.map((value) => ({ value }));
            },
            ticks: { maxRotation: 0, padding: 7, color: "#a5aab5", font: { size: 12 },
              callback: (v) => (spansDays ? monthDay : timeLabel).format(new Date(v)) } },
          y: { type: "linear", suggestedMin: Math.max(0, low - margin), suggestedMax: high + margin,
            border: { display: false, dash: [3, 4] }, grid: { color: "#373b46", drawTicks: false },
            ticks: { precision: 0, maxTicksLimit: 5, padding: 9, color: "#a5aab5", font: { size: 12 },
              callback: (v) => number.format(v) } }
        },
        plugins: { legend: { display: false }, tooltip: {
          displayColors: false, backgroundColor: "#111318", borderColor: "#565a65", borderWidth: 1,
          cornerRadius: 6, padding: 10, titleColor: "#c5c8d0", bodyColor: "#fff",
          callbacks: { title: (items) => items.length ? formatTimestamp(items[0].parsed.x) : "",
            label: (item) => rpText(item.parsed.y) + " RP" }
        } }
      }
    });
  }

  function render(data) {
    const { current, daily, status } = data;
    const state = status?.state || "empty";
    const attempt = parsedDate(status?.attempted_at);
    const message = (status?.message || "") + (attempt && state === "error" ? "（試行 " + fullTime.format(attempt) + " JST）" : "");
    setStatus(state, message);
    const date = parsedDate(data.generated_at) || new Date();
    text("date", calendar.format(date));
    const platform = String(data.platform || "").toUpperCase();
    text("platform", ({ PS4: "PS5", PS5: "PS5", PC: "PC", X1: "Xbox", SWITCH: "Switch" })[platform] || platform || "—");
    text("player", data.player_name || ""); el("player-meta").hidden = !data.player_name;
    const recorded = parsedDate(current?.recorded_at);
    text("last-record", recorded ? shortDate.format(recorded) + " " + fullTime.format(recorded) + " JST" : "未取得");
    if (recorded) el("last-record").dateTime = current.recorded_at;
    else el("last-record").removeAttribute("datetime");
    text("rank-name", rankText(current?.rank_label)); el("rank-name").style.color = tierColor(current?.rank_label);
    text("current-rp", rpText(current?.rp));
    setDelta(el("hero-delta"), daily.rp_change, " RP"); setDelta(el("daily-change"), daily.rp_change);
    text("first-rp", rpText(daily.first_rp)); text("max-rp", rpText(daily.max_rp)); text("min-rp", rpText(daily.min_rp));
    text("record-count", "記録 " + number.format(daily.record_count) + " 件");
    const waitingForComparison = daily.record_count === 1 && daily.rp_change === null;
    el("change-note").hidden = !waitingForComparison;
    text("change-note", waitingForComparison ? "記録1件・比較待ち" : "");
    histories = { history: data.history || [], change_history: data.change_history || [] };
    renderHistory();
    const interval = data.intervals?.collector || 300;
    text("api-interval", interval % 60 === 0 ? interval / 60 + "分" : interval + "秒");
    renderChart(data.points || []);
  }

  async function refresh() {
    if (busy) return;
    busy = true;
    refreshButton.disabled = true;
    refreshButton.textContent = "更新中…";
    const days = chartDays;
    const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 12000);
    try {
      const response = await fetch("/api/dashboard?days=" + days, { cache: "no-store", signal: controller.signal });
      if (!response.ok) throw new Error("dashboard");
      const data = await response.json();
      if (days !== chartDays) return;
      render(data);
      const updatedAt = new Date();
      el("view-updated-at").dateTime = updatedAt.toISOString();
      text("view-updated-at", formatTimestamp(updatedAt));
      el("refresh-error").hidden = true;
      loaded = true;
      chartLoaded = true;
    } catch {
      if (days !== chartDays) return;
      text("refresh-error", loaded
        ? "画面の更新に失敗しました。前回表示した戦績を表示しています。"
        : "戦績を読み込めませんでした。「画面を更新」から再試行できます。");
      el("refresh-error").hidden = false;
      if (!chartLoaded) showChartMessage("グラフのデータを取得できませんでした。");
      if (!loaded) {
        setStatus("unknown");
        const cell = el("history-body").querySelector(".table-empty");
        if (cell) cell.textContent = "データを取得できませんでした。";
      }
    } finally {
      clearTimeout(timer);
      busy = false;
      // 通信中に切り替えた場合は、最後に選んだ期間のデータだけを反映する。
      if (days !== chartDays) {
        refresh();
      } else {
        refreshButton.disabled = false;
        refreshButton.textContent = "画面を更新";
      }
    }
  }

  const chartButtons = el("chart-periods").querySelectorAll("button");
  for (const button of chartButtons) {
    button.addEventListener("click", () => {
      const days = button.dataset.chartDays;
      if (days === chartDays) return;
      chartDays = days;
      chartLoaded = false;
      for (const option of chartButtons) {
        option.setAttribute("aria-pressed", String(option === button));
      }
      if (chart) { chart.destroy(); chart = null; }
      text("chart-reader", "");
      showChartMessage("読み込み中…");
      refresh();
    });
  }
  el("chart").addEventListener("keydown", (event) => {
    if (!chart || !["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    if (event.key === "Home") selected = 0;
    else if (event.key === "End") selected = chartPoints.length - 1;
    else selected = Math.max(0, Math.min(chartPoints.length - 1, selected + (event.key === "ArrowRight" ? 1 : -1)));
    const point = chart.getDatasetMeta(0).data[selected], active = [{ datasetIndex: 0, index: selected }];
    chart.setActiveElements(active); chart.tooltip.setActiveElements(active, { x: point.x, y: point.y }); chart.update("none");
    text("chart-reader", formatTimestamp(chartPoints[selected].x) + "、" + rpText(chartPoints[selected].y) + " RP");
  });
  const historyButtons = el("history-modes").querySelectorAll("button");
  for (const button of historyButtons) {
    button.addEventListener("click", () => {
      const mode = button.dataset.historyMode;
      if (mode === historyMode) return;
      historyMode = mode;
      page = 0;
      for (const option of historyButtons) {
        option.setAttribute("aria-pressed", String(option === button));
      }
      if (loaded) renderHistory();
    });
  }
  el("history-prev").addEventListener("click", () => { if (page > 0) { page--; renderHistory(); } });
  el("history-next").addEventListener("click", () => {
    if ((page + 1) * pageSize < histories[historyMode].length) { page++; renderHistory(); }
  });
  refreshButton.addEventListener("click", refresh);
  let wasHidden = document.hidden;
  document.addEventListener("visibilitychange", () => {
    const hidden = document.hidden;
    const returnedToTab = wasHidden && !hidden;
    wasHidden = hidden;
    if (returnedToTab) refresh();
  });
  text("date", calendar.format(new Date()));
  refresh();
})();
