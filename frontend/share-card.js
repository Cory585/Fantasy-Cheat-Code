"use strict";

// Shareable result cards: a 1200×630 PNG of a trade verdict, a start/sit call, or a lineup,
// for pasting into a league chat, plus a link that reopens the same result.
// Exposes `window.ShareCard.button(getCard)`: a Share button that, when pressed, draws the
// card from `getCard()` and opens a small panel under it with a preview and Copy image,
// Download, and Copy link. The card is drawn on a <canvas> in the browser (no server, no
// third-party service), with the site's fonts and colors in the current theme.
//
// A card: {
//   headline: "Team A wins this trade", detail: "The value gap is 12.4% in Team A's favor.",
//   columns: [{ title: "Team A gives", rows: [{ label: "Justin Jefferson", pos: "WR", value: "41.2" }] }],
//   reasons: [{ text: "Gets the best player in the deal", effect: "plus" | "minus" | null }],
//   filename: "trade", link: location.href,
// }
// Names come from outside providers; canvas text is never parsed as markup.

window.ShareCard = (() => {
  const { el, copyText } = window.PlayerUI;
  const W = 1200;
  const H = 630;
  const PAD = 64;
  const DISPLAY = '"Barlow Condensed", "Arial Narrow", sans-serif';
  const BODY = 'Barlow, system-ui, sans-serif';

  // Colors from the page's tokens, so the card matches the theme the person is using.
  function palette() {
    const css = getComputedStyle(document.documentElement);
    const v = (name, fallback) => css.getPropertyValue(name).trim() || fallback;
    const pos = {};
    for (const p of ["QB", "RB", "WR", "TE", "K", "DST"]) pos[p] = v(`--pos-${p}`, "#888");
    return {
      bg: v("--surface", "#fff"), ink: v("--ink", "#18211d"), muted: v("--muted", "#56655d"),
      line: v("--line", "#d5dbd8"), band: v("--turf", "#2e6a4c"), good: v("--good", "#1d63a6"),
      bad: v("--bad", "#b3470c"), pos,
    };
  }

  async function fontsReady() {
    try {
      await Promise.all([
        document.fonts.load(`700 64px ${DISPLAY}`), document.fonts.load(`600 30px ${DISPLAY}`),
        document.fonts.load(`500 28px ${BODY}`), document.fonts.load(`400 24px ${BODY}`),
      ]);
    } catch {
      // fall back to the system faces in the font stacks
    }
  }

  // Cut text to fit `max` pixels, ending in an ellipsis.
  function fit(ctx, text, max) {
    if (ctx.measureText(text).width <= max) return text;
    let lo = 0;
    let hi = text.length;
    while (lo < hi) {
      const mid = Math.ceil((lo + hi) / 2);
      if (ctx.measureText(`${text.slice(0, mid)}…`).width <= max) lo = mid;
      else hi = mid - 1;
    }
    return `${text.slice(0, lo).trimEnd()}…`;
  }

  // Wrap text into at most `lines` lines of `max` pixels; the last one is cut to fit.
  function wrap(ctx, text, max, lines) {
    const words = text.split(/\s+/).filter(Boolean);
    const out = [];
    let i = 0;
    while (i < words.length && out.length < lines) {
      if (out.length === lines - 1) {
        out.push(fit(ctx, words.slice(i).join(" "), max));
        break;
      }
      let line = words[i++];
      while (i < words.length && ctx.measureText(`${line} ${words[i]}`).width <= max) line += ` ${words[i++]}`;
      out.push(fit(ctx, line, max));
    }
    return out;
  }

  // Relative luminance of a #rrggbb color (WCAG), to pick readable text on it.
  function luminance(hex) {
    const m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex.trim());
    if (!m) return 0.5;
    const [r, g, b] = m.slice(1).map((h) => {
      const v = parseInt(h, 16) / 255;
      return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  }
  const textOn = (hex) => ((1.05) / (luminance(hex) + 0.05) >= (luminance(hex) + 0.05) / 0.0589 ? "#ffffff" : "#101a15");

  function pill(ctx, x, y, text, color, c) {
    ctx.font = `600 18px ${DISPLAY}`;
    const w = Math.max(44, ctx.measureText(text).width + 18);
    ctx.fillStyle = color;
    ctx.beginPath();
    if (ctx.roundRect) ctx.roundRect(x, y - 15, w, 28, 6);
    else ctx.rect(x, y - 15, w, 28);
    ctx.fill();
    // White or near-black text, whichever reads better on this position's color.
    ctx.fillStyle = textOn(color);
    ctx.textBaseline = "middle";
    ctx.fillText(text, x + (w - ctx.measureText(text).width) / 2, y);
    ctx.fillStyle = c.ink;
    return w;
  }

  async function draw(card) {
    await fontsReady();
    const c = palette();
    const canvas = document.createElement("canvas");
    canvas.width = W;
    canvas.height = H;
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = c.bg;
    ctx.fillRect(0, 0, W, H);
    ctx.fillStyle = c.band;
    ctx.fillRect(0, 0, W, 10);
    ctx.textBaseline = "alphabetic";

    // Headline and detail.
    let y = PAD + 52;
    ctx.fillStyle = c.ink;
    ctx.font = `700 60px ${DISPLAY}`;
    for (const line of wrap(ctx, card.headline, W - PAD * 2, card.headlineLines || 2)) {
      ctx.fillText(line, PAD, y);
      y += 62;
    }
    if (card.detail) {
      ctx.fillStyle = c.muted;
      ctx.font = `500 26px ${BODY}`;
      ctx.fillText(fit(ctx, card.detail, W - PAD * 2), PAD, y - 18);
      y += 30;
    }

    // Columns of players. Rows shrink to fit; past that, a column ends in "+N more".
    const footerTop = H - 76;
    const reasons = (card.reasons || []).slice(0, 3);
    const reasonsHeight = reasons.length ? reasons.length * 34 + 16 : 0;
    const columns = (card.columns || []).filter((col) => col.rows.length).slice(0, 2);
    const colGap = 48;
    const colWidth = (W - PAD * 2 - colGap * (columns.length - 1)) / Math.max(1, columns.length);
    const top = y + 8;
    const space = footerTop - reasonsHeight - top - 40;
    const most = Math.max(1, ...columns.map((col) => col.rows.length));
    const rowH = Math.max(26, Math.min(48, space / most));
    // Rows that fit; a column with more keeps its last line for "+N more".
    const fits = Math.max(1, Math.floor(space / rowH));
    let columnsBottom = top + 36;
    columns.forEach((col, i) => {
      const x = PAD + i * (colWidth + colGap);
      ctx.fillStyle = c.muted;
      ctx.font = `600 22px ${DISPLAY}`;
      ctx.textBaseline = "alphabetic";
      ctx.fillText(fit(ctx, col.title, colWidth), x, top + 20);
      ctx.fillStyle = c.line;
      ctx.fillRect(x, top + 30, colWidth, 2);
      const shown = col.rows.length > fits ? fits - 1 : col.rows.length;
      col.rows.slice(0, shown).forEach((row, r) => {
        const cy = top + 36 + rowH * r + rowH / 2;
        let tx = x;
        if (row.pos) tx += pill(ctx, x, cy, row.pos, c.pos[row.pos] || c.line, c) + 12;
        ctx.textBaseline = "middle";
        ctx.font = `500 ${rowH >= 40 ? 28 : 24}px ${BODY}`;
        let valueW = 0;
        if (row.value) {
          ctx.font = `700 ${rowH >= 40 ? 30 : 26}px ${DISPLAY}`;
          valueW = ctx.measureText(row.value).width;
          ctx.fillStyle = c.ink;
          ctx.fillText(row.value, x + colWidth - valueW, cy);
          ctx.font = `500 ${rowH >= 40 ? 28 : 24}px ${BODY}`;
        }
        ctx.fillStyle = c.ink;
        ctx.fillText(fit(ctx, row.label, colWidth - (tx - x) - valueW - 16), tx, cy);
      });
      let bottom = top + 36 + rowH * shown;
      if (col.rows.length > shown) {
        ctx.fillStyle = c.muted;
        ctx.font = `400 20px ${BODY}`;
        ctx.textBaseline = "middle";
        ctx.fillText(`+${col.rows.length - shown} more`, x, bottom + rowH / 2);
        bottom += rowH;
      }
      columnsBottom = Math.max(columnsBottom, bottom);
    });

    // Reasons, each with a drawn plus or minus (not just a color), right under the players.
    let ry = Math.min(columnsBottom + 40, footerTop - reasonsHeight + 24);
    for (const reason of reasons) {
      const sign = reason.effect === "plus" ? "+" : reason.effect === "minus" ? "−" : "•";
      ctx.fillStyle = reason.effect === "minus" ? c.bad : reason.effect === "plus" ? c.good : c.muted;
      ctx.font = `700 26px ${BODY}`;
      ctx.textBaseline = "middle";
      ctx.fillText(sign, PAD, ry);
      ctx.fillStyle = c.ink;
      ctx.font = `400 24px ${BODY}`;
      ctx.fillText(fit(ctx, reason.text, W - PAD * 2 - 32), PAD + 30, ry);
      ry += 34;
    }

    // Footer: the site's name and where to find it.
    ctx.fillStyle = c.line;
    ctx.fillRect(PAD, footerTop, W - PAD * 2, 2);
    ctx.textBaseline = "middle";
    ctx.fillStyle = c.ink;
    ctx.font = `700 28px ${DISPLAY}`;
    ctx.fillText("Fantasy Cheat Code", PAD, footerTop + 38);
    ctx.fillStyle = c.muted;
    ctx.font = `400 22px ${BODY}`;
    const where = location.host + location.pathname;
    ctx.fillText(where, W - PAD - ctx.measureText(where).width, footerTop + 38);
    return canvas;
  }

  const toBlob = (canvas) => new Promise((resolve) => canvas.toBlob(resolve, "image/png"));

  async function copyImage(canvas) {
    if (!window.ClipboardItem || !navigator.clipboard?.write) return false;
    try {
      // Passing the promise keeps Safari's user-gesture window open while the PNG encodes.
      await navigator.clipboard.write([new ClipboardItem({ "image/png": toBlob(canvas) })]);
      return true;
    } catch {
      return false;
    }
  }

  async function download(canvas, filename) {
    const blob = await toBlob(canvas);
    const url = URL.createObjectURL(blob);
    const link = el("a");
    link.href = url;
    link.download = `${filename || "fantasy-cheat-code"}.png`;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  // The Share button and its panel. `getCard` runs on each press, so the card shows the
  // result on screen at that moment. Returns a wrapper to put next to the result.
  function button(getCard) {
    const wrap = el("div", "share-card");
    const open = el("button", "btn btn-quiet share-card-open", "Share image");
    open.type = "button";
    open.setAttribute("aria-expanded", "false");
    const panel = el("div", "share-card-panel");
    panel.hidden = true;
    const id = `share-card-panel-${Math.random().toString(36).slice(2, 8)}`;
    panel.id = id;
    open.setAttribute("aria-controls", id);
    wrap.append(open, panel);

    let canvas = null;
    let card = null;
    const status = el("p", "share-card-status");
    status.setAttribute("role", "status");

    function actionButton(text, run) {
      const b = el("button", "btn btn-quiet btn-small", text);
      b.type = "button";
      b.addEventListener("click", run);
      return b;
    }

    async function show() {
      card = getCard();
      if (!card) return;
      open.disabled = true;
      status.textContent = "Making the card…";
      panel.replaceChildren(status);
      panel.hidden = false;
      open.setAttribute("aria-expanded", "true");
      try {
        canvas = await draw(card);
      } catch {
        status.textContent = "Couldn't make the card in this browser. You can still copy the link.";
        canvas = null;
      }
      open.disabled = false;
      const preview = el("img", "share-card-preview");
      if (canvas) {
        preview.src = canvas.toDataURL("image/png");
        preview.alt = `Share card: ${card.headline}`;
        preview.width = W;
        preview.height = H;
      }
      const actions = el("div", "share-card-actions");
      if (canvas) {
        actions.append(
          actionButton("Copy image", async () => {
            status.textContent = (await copyImage(canvas))
              ? "Image copied. Paste it into your league chat."
              : "This browser can't copy images. Use Download instead.";
          }),
          actionButton("Download", async () => {
            await download(canvas, card.filename);
            status.textContent = "Downloaded.";
          }),
        );
      }
      actions.append(
        actionButton("Copy link", async () => {
          status.textContent = (await copyText(card.link || location.href))
            ? "Link copied: it opens this same result." : "Couldn't copy the link.";
        }),
        actionButton("Close", () => hide(true)),
      );
      if (canvas) status.textContent = "";
      panel.replaceChildren(...(canvas ? [preview] : []), actions, status);
      actions.querySelector("button")?.focus();
    }

    function hide(focusBack) {
      panel.hidden = true;
      open.setAttribute("aria-expanded", "false");
      if (focusBack) open.focus();
    }

    open.addEventListener("click", () => (panel.hidden ? show() : hide(false)));
    panel.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        event.preventDefault();
        hide(true);
      }
    });
    return wrap;
  }

  return { button, draw };
})();
