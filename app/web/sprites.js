// Each character is one pixel. The same tiles appear on the board and in its legend.
const palette = {
  x: "#27382f", p: "#31616a", b: "#548b92", h: "#94c7bd", w: "#fff3cd",
  o: "#d87c4e", s: "#945840", y: "#edb94d", l: "#ffe89c", d: "#986633",
  g: "#568055", m: "#a4d883", f: "#e38d77", r: "#aa645c", a: "#768966",
};
const patterns = {
  P: [
    "................", ".....xxxxx......", "....xhhbbbx.....", "...xbbbppbbx....",
    "...xphwwwppxx...", "...xpwwwxwwpx...", "....xwwwwwwx....", ".....xxxxxx.....",
    "....xooowox.....", "...xsoooosox....", "...xwxoosxwx....", "....xxssxxx.....",
    ".....xpppx......", "....xppxppx.....", "....xxxxxxx.....", "................",
  ],
  K: [
    "................", "................", "..xxxxxx........", ".xdlllyyx.......",
    ".xlyxxlyx.......", ".xlyxxlyxxxxxx..", ".xlyyylllllllyx.", "..xdyyyyyydyyxx.",
    "...xxxxxxxyxyx..", "..........xxxx..", "................", "................",
  ],
  D: [
    "................", "...xxxxxxxxxx...", "...xlllyyyyydx..", "...xydydydyydx..",
    "...xydydydyydx..", "...xdddddddddx..", "...xyyxxxxxxdx..", "...xyyxlllyxdx..",
    "...xyyxlyxyxdx..", "...xyyxlyxyxdx..", "...xyyxxxxxxdx..", "...xydydydyydx..",
    "...xydydydyydx..", "...xdddddddddx..", "...xxxxxxxxxxx..", "................",
  ],
  E: [
    "................", "....xxx.........", "....xwxxxxxx....", "....xwxfffrxxx..",
    "....xwxffffrrx..", "....xwxrrrxxx...", "....xwxxxxx.....", "....xwx.........",
    "....xwx.........", "....xwx.........", "....xwx.........", "....xwx.........",
    "...xxxxx........", "..xgggggx.......", "..xxxxxxx.......", "................",
  ],
  "#": [
    "................", "................", ".xxxxxxxxxxxxxx.", ".xaaaaxaaaaaaax.",
    ".xggggxgggggggx.", ".xggggxgggggggx.", ".xxxxxxxxxxxxxx.", ".xaaaaaaaaxaaax.",
    ".xggggggggxgggx.", ".xggggggggxgggx.", ".xxxxxxxxxxxxxx.", "................",
  ],
};

export function sprite(tile) {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 16;
  canvas.className = "sprite";
  canvas.setAttribute("aria-hidden", "true");
  const ctx = canvas.getContext("2d");
  const rows = patterns[tile];
  const top = Math.floor((16 - rows.length) / 2);
  rows.forEach((row, y) => [...row].forEach((pixel, x) => {
    if (pixel === ".") return;
    ctx.fillStyle = palette[pixel];
    ctx.fillRect(x, y + top, 1, 1);
  }));
  return canvas;
}
