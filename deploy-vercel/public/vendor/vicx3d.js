/* VicX 3D — lightweight game-engine set viewer.
   Native WebGPU renderer (instanced blocky cubes) with WebGL2 fallback.
   A tiny WebAssembly module (compiled from C, embedded below) does scene
   placement hashing + character bounce/sway physics-lite.
   No external downloads. window.VicX3D.mount(canvas, set, {onInfo}) */
(function () {
'use strict';
var WASM_B64 = 'AGFzbQEAAAABDQJgAn9/AX1gAn19AX0DBAMAAQEFAwEAAQcjBAZtZW1vcnkCAAZoYXNoMDEAAAZib3VuY2UAAQRzd2F5AAIKnQIDOQAgAUGv1tO+AmwgAEGxz9myAWxqIgBBDXYgAHNB4b7G3wRsIgBB////B3EgAEEQdnOzQwAAgDOUC3cAIABDAABAQJQgAZIiACAAQ9sPyUCV/ACyQ9sPycCUkiIAQ9sPycCSIAAgAEPbD0lAXhsiAEPbD8lAkiAAIABD2w9JwF0bIgAgACAAlCIAQwAAwMCVQwAAgD+SIAAgAJRDAADwQpWSlCIAjCAAIABDAAAAAF0bC2kAIABDmpnZP5QgAZIiACAAQ9sPyUCV/ACyQ9sPycCUkiIAQ9sPycCSIAAgAEPbD0lAXhsiAEPbD8lAkiAAIABD2w9JwF0bIgAgACAAlCIAQwAAwMCVQwAAgD+SIAAgAJRDAADwQpWSlAsAKwRuYW1lAAsKcGxhY2Uud2FzbQEXAwAGaGFzaDAxAQZib3VuY2UCBHN3YXkAZwlwcm9kdWNlcnMBDHByb2Nlc3NlZC1ieQEMVWJ1bnR1IGNsYW5nQDIzLjEuOCAoKysyMDI2MTIwMTA3NDAyNSswN2QxZWVkNzgzZjMtMX5leHAxfjIwMjYxMjAxMTk0MDM2LjEwNCkAlAEPdGFyZ2V0X2ZlYXR1cmVzCCsLYnVsay1tZW1vcnkrD2J1bGstbWVtb3J5LW9wdCsWY2FsbC1pbmRpcmVjdC1vdmVybG9uZysKbXVsdGl2YWx1ZSsPbXV0YWJsZS1nbG9iYWxzKxNub250cmFwcGluZy1mcHRvaW50Kw9yZWZlcmVuY2UtdHlwZXMrCHNpZ24tZXh0';
var wasm = null, wasmReady = null;
function loadWasm() {
  if (wasmReady) return wasmReady;
  wasmReady = (async function () {
    try {
      var bin = atob(WASM_B64), bytes = new Uint8Array(bin.length);
      for (var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      var r = await WebAssembly.instantiate(bytes, {});
      wasm = r.instance.exports;
      return true;
    } catch (e) { wasm = null; return false; }
  })();
  return wasmReady;
}
function hash01(seed, i) {
  if (wasm) return wasm.hash01(seed | 0, i | 0);
  var x = Math.sin(seed * 374761393 + i * 668265263) * 43758.5453;
  return x - Math.floor(x);
}
function hex(c, d) {
  var m = /^#?([0-9a-f]{6})$/i.exec(String(c || ''));
  if (!m) c = d || '#38bdf8', m = /^#?([0-9a-f]{6})$/i.exec(c);
  var n = parseInt(m[1], 16);
  return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
}
function shade(c, f) { return [Math.min(1, c[0] * f), Math.min(1, c[1] * f), Math.min(1, c[2] * f)]; }
function mix(a, b, t) { return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t]; }

/* ---------- procedural blocky scene from set JSON ---------- */
function buildScene(set) {
  var boxes = [], dyn = [];
  var name = (set.name || '') + ' ' + (set.mood || '') + ' ' + (set.description || '');
  var props = (set.props || []).map(String);
  var all = (name + ' ' + props.join(' ')).toLowerCase();
  var pal = (set.colors && set.colors.length ? set.colors : ['#38bdf8', '#22c55e', '#fbbf24']).map(function (c) { return hex(c); });
  while (pal.length < 3) pal.push(pal[pal.length - 1]);
  var seed = 7; for (var si = 0; si < name.length; si++) seed = (seed * 31 + name.charCodeAt(si)) | 0;
  var night = /night|spooky|haunted|space|moon|dark|midnight|halloween/.test(all);
  var lava = /lava|volcano|magma|fire|hell/.test(all);
  var snow = /snow|winter|christmas|frozen|ice/.test(all);
  var beach = /beach|ocean|sand|island/.test(all);
  var sky = night ? hex('#0b1026') : lava ? hex('#2a0f0a') : mix(pal[0], hex('#bfe8ff'), .55);
  var ground = snow ? hex('#e8f4ff') : beach ? hex('#f2d492') : lava ? hex('#3a2320') :
    /jungle|forest|grass|town|school|candy/.test(all) ? mix(hex('#3f9e4d'), pal[1], .35) : mix(pal[1], hex('#8a8f98'), .45);
  function B(x, y, z, sx, sy, sz, col, ry, em, group) {
    var b = { x: x, y: y, z: z, sx: sx, sy: sy, sz: sz, ry: ry || 0, c: col, e: em || 0, g: group || null };
    boxes.push(b); if (group) dyn.push(b); return b;
  }
  // baseplate + studs (Roblox-style)
  B(0, -.55, 0, 26, 1.1, 26, shade(ground, .82));
  B(0, .02, 0, 24, .12, 24, ground);
  for (var gx = -11; gx <= 11; gx += 2) for (var gz = -11; gz <= 11; gz += 2)
    B(gx, .14, gz, .55, .12, .55, shade(ground, 1.09));
  if (beach || /pond|water|ocean|waterfall/.test(all)) B(0, .1, -9.5, 24, .16, 5, hex('#1d9fd8'), 0, .12);
  if (lava) { B(0, .1, -8.5, 20, .18, 4.6, hex('#ff5a00'), 0, .95); B(-6, .12, 7, 7, .18, 3.4, hex('#ff7b00'), 0, .95); }
  if (snow) for (var s = 0; s < 26; s++) B(-11 + hash01(seed, s) * 22, .16, -11 + hash01(seed, s + 99) * 22, 1.4, .14, 1.4, hex('#ffffff'));
  // centre stage
  B(0, .18, 1.5, 9, .18, 7, mix(ground, pal[2], .35));
  function house(x, z, ry, col, roof) {
    B(x, 1.6, z, 4.2, 3.2, 3.6, col, ry);
    B(x, 3.55, z, 4.9, .7, 4.3, roof, ry);
    B(x, 4.15, z, 3.4, .6, 3.0, shade(roof, 1.12), ry);
    var dx = Math.sin(ry), dz = Math.cos(ry);
    B(x + dx * 1.85, 1.05, z + dz * 1.85, 1, 2.1, .18, hex('#5b3a24'), ry);
    B(x - dz * 1.25 + dx * 1.84, 2.1, z + dx * 1.25 + dz * 1.84, .95, .95, .14, night ? hex('#ffd76a') : hex('#bfe8ff'), ry, night ? .8 : .05);
    B(x + dz * 1.25 + dx * 1.84, 2.1, z - dx * 1.25 + dz * 1.84, .95, .95, .14, night ? hex('#ffd76a') : hex('#bfe8ff'), ry, night ? .8 : .05);
  }
  function tree(x, z, col, trunk, big) {
    var h = big ? 2.6 : 1.7;
    B(x, h / 2, z, .55, h, .55, trunk || hex('#7a4a28'));
    B(x, h + 1, z, 2.2, 2, 2.2, col); B(x, h + 2.1, z, 1.5, 1.3, 1.5, shade(col, 1.15));
    if (snow) B(x, h + 2.85, z, 1.6, .22, 1.6, hex('#ffffff'));
  }
  function lamp(x, z, col) {
    B(x, 1.5, z, .22, 3, .22, hex('#2b2f36'));
    B(x, 3.2, z, .62, .62, .62, col || hex('#ffd76a'), 0, .95);
  }
  function character(x, z, ry, shirt, pants, skin, i) {
    var g = 'char' + i;
    B(x - .34, .55, z, .5, 1.1, .55, pants, ry, 0, g); B(x + .34, .55, z, .5, 1.1, .55, pants, ry, 0, g);
    B(x, 1.72, z, 1.25, 1.25, .62, shirt, ry, 0, g);
    B(x - .92, 1.72, z, .42, 1.2, .5, skin, ry, 0, g); B(x + .92, 1.72, z, .42, 1.2, .5, skin, ry, 0, g);
    B(x, 2.92, z, 1.02, 1.02, .95, skin, ry, 0, g);
    var dx = Math.sin(ry), dz = Math.cos(ry);
    B(x - .24 * dz + dx * .5, 3.02, z + .24 * dx + dz * .5, .14, .2, .06, hex('#141414'), ry, 0, g);
    B(x + .24 * dz + dx * .5, 3.02, z - .24 * dx + dz * .5, .14, .2, .06, hex('#141414'), ry, 0, g);
    B(x + dx * .5, 2.72, z + dz * .5, .42, .1, .06, hex('#141414'), ry, 0, g);
    B(x, 3.55, z, 1.1, .28, 1.02, shade(shirt, .75), ry, 0, g); // cap/hair
  }
  var builders = [
    [/fountain/, function (x, z) { B(x, .5, z, 3.4, 1, 3.4, hex('#cbd5e1')); B(x, .95, z, 2.9, .25, 2.9, hex('#38bdf8'), 0, .25); B(x, 1.7, z, .6, 1.8, .6, hex('#94a3b8')); B(x, 2.8, z, 1.5, .3, 1.5, hex('#7dd3fc'), 0, .3); }],
    [/house|building|shop|school|gingerbread|base|cabin|hut/, function (x, z, ry, i) { house(x, z, ry, mix(pal[i % 3], hex('#ffffff'), .45), pal[(i + 1) % 3]); }],
    [/tower|castle|turret/, function (x, z, ry, i) { B(x, 3, z, 3, 6, 3, hex('#8b95a5'), ry); for (var k = -1; k <= 1; k++) B(x + k * 1.05, 6.45, z, .8, .9, .8, hex('#6b7280'), ry); B(x, 4.4, z + 1.56, .8, 1.6, .12, pal[2], ry, .1); }],
    [/rocket/, function (x, z) { B(x, 2.6, z, 1.7, 5.2, 1.7, hex('#e5e7eb')); B(x, 5.7, z, 1.1, 1.2, 1.1, hex('#ef4444')); B(x, 3.8, z + .88, .8, .8, .12, hex('#38bdf8'), 0, .4); B(x - 1.15, .8, z, .5, 1.8, 1.1, hex('#ef4444')); B(x + 1.15, .8, z, .5, 1.8, 1.1, hex('#ef4444')); }],
    [/pine|christmas tree|giant.*tree/, function (x, z) { tree(x, z, hex('#177245'), hex('#6b4226'), true); B(x, 5.6, z, .5, .5, .5, hex('#fbbf24'), 0, .9); }],
    [/lollipop|candy/, function (x, z, ry, i) { B(x, 1.4, z, .3, 2.8, .3, hex('#ffffff')); B(x, 3.5, z, 1.9, 1.9, .45, pal[i % 3], ry, .15); B(x, 3.5, z + .26, 1.1, 1.1, .1, hex('#ffffff'), ry, .1); }],
    [/palm/, function (x, z, ry, i) { B(x, 1.8, z, .45, 3.6, .45, hex('#a16207'), .18); for (var k = 0; k < 4; k++) B(x + Math.cos(k * 1.57) * 1.2, 3.9, z + Math.sin(k * 1.57) * 1.2, 2.3, .22, .7, hex('#22c55e'), k * 1.57); }],
    [/tree|jungle|forest|vine/, function (x, z, ry, i) { tree(x, z, mix(hex('#22c55e'), pal[1], .4), null, i % 2 === 0); }],
    [/umbrella/, function (x, z, ry, i) { B(x, 1.1, z, .16, 2.2, .16, hex('#e5e7eb')); B(x, 2.45, z, 3, .35, 3, pal[i % 3], .6); B(x, 2.7, z, 1.8, .3, 1.8, hex('#ffffff'), .6); }],
    [/desk|table/, function (x, z, ry, i) { for (var k = -1; k <= 1; k++) { B(x + k * 1.7, .75, z, 1.4, .18, .9, hex('#d6a35c'), ry); B(x + k * 1.7, .35, z, 1.2, .7, .7, hex('#8a5a33'), ry); B(x + k * 1.7, .45, z + 1, .8, .9, .25, pal[i % 3], ry); } }],
    [/chalkboard|board|sign/, function (x, z, ry) { B(x, 2, z, 4.4, 2.4, .25, hex('#14532d'), ry); B(x, 2, z + .16, 4, 2, .08, hex('#166534'), ry); B(x - 1, 2.4, z + .24, 1.6, .18, .05, hex('#ffffff'), ry, .2); B(x + .6, 1.8, z + .24, 2, .18, .05, hex('#ffffff'), ry, .2); }],
    [/locker|door/, function (x, z, ry, i) { for (var k = -1; k <= 1; k++) { B(x + k * 1.05, 1.5, z, .95, 3, .7, pal[(i + k + 3) % 3], ry); B(x + k * 1.05, 2.3, z + .38, .6, .5, .06, shade(pal[(i + k + 3) % 3], .7), ry); } }],
    [/clock/, function (x, z, ry) { B(x, 2.2, z, 1.4, 4.4, .8, hex('#6b4226'), ry); B(x, 3.8, z + .45, 1.05, 1.05, .1, hex('#fef3c7'), ry, .25); B(x, 3.8, z + .53, .1, .8, .05, hex('#111111'), ry); }],
    [/lamp|lantern|light|string/, function (x, z, ry, i) { lamp(x, z, i % 2 ? pal[2] : hex('#ffd76a')); lamp(x + 3.4, z + .6, hex('#ffd76a')); }],
    [/bench/, function (x, z, ry) { B(x, .65, z, 2.6, .22, .8, hex('#a16207'), ry); B(x, 1.15, z - .35, 2.6, .7, .18, hex('#a16207'), ry); B(x - 1, .3, z, .25, .6, .7, hex('#57534e'), ry); B(x + 1, .3, z, .25, .6, .7, hex('#57534e'), ry); }],
    [/fence|candy-cane/, function (x, z, ry, i) { for (var k = -2; k <= 2; k++) B(x + k * 1.05, .8, z, .28, 1.6, .28, k % 2 ? hex('#ffffff') : pal[0], ry); B(x, 1.25, z, 5.2, .22, .2, hex('#ffffff'), ry); }],
    [/bridge|drawbridge/, function (x, z, ry) { for (var k = -3; k <= 3; k++) B(x + k * .95, .7 + Math.cos(k / 3 * 1.2) * .5, z, .9, .22, 2.2, hex('#a16207'), ry); }],
    [/waterfall/, function (x, z) { B(x, 2.6, z - 1, 4.5, 5.2, 1.6, hex('#64748b')); B(x, 2.4, z + .1, 2.2, 4.8, .5, hex('#38bdf8'), 0, .35); B(x, .3, z + 1.6, 3.6, .3, 2, hex('#7dd3fc'), 0, .3); }],
    [/sandcastle|castle/, function (x, z) { B(x, .8, z, 2.6, 1.6, 2.6, hex('#ecd29a')); B(x - 1.5, 1.2, z, 1, 2.4, 1, hex('#e3c37e')); B(x + 1.5, 1.2, z, 1, 2.4, 1, hex('#e3c37e')); B(x, 2.5, z, .18, 1.4, .18, hex('#ffffff')); B(x + .45, 3, z, .8, .45, .08, pal[0], 0, .15); }],
    [/rock|hill|gumdrop|mountain/, function (x, z, ry, i) { B(x, .9, z, 2.6, 1.8, 2.4, mix(pal[i % 3], hex('#9ca3af'), .5), ry); B(x, 2.1, z, 1.7, .9, 1.6, mix(pal[i % 3], hex('#d1d5db'), .45), ry + .4); }],
    [/star|glowing/, function (x, z, ry, i) { for (var k = 0; k < 6; k++) B(x - 3 + k * 1.2, 4.6 + hash01(seed, k + i) * 2.4, z - 1, .34, .34, .34, hex('#fef08a'), k, 1); }],
    [/banner|armour|armor/, function (x, z, ry, i) { B(x, 2.4, z, .22, 4.8, .22, hex('#57534e')); B(x + .75, 3.7, z, 1.3, 2.1, .1, pal[i % 3], 0, .12); }],
    [/bell/, function (x, z) { B(x, 2, z, .3, 4, .3, hex('#78716c')); B(x, 4.3, z, 1.2, 1.3, 1.2, hex('#fbbf24'), 0, .35); }],
    [/cobweb|spooky|ghost/, function (x, z, ry, i) { B(x, 3.4, z, 2.6, .16, 2.6, hex('#e5e7eb'), ry, .12); B(x, 1.6, z, .9, 1.7, .7, hex('#f8fafc'), 0, .35); B(x - .2, 1.95, z + .38, .14, .2, .06, hex('#111111')); B(x + .2, 1.95, z + .38, .14, .2, .06, hex('#111111')); }],
    [/crosswalk|street|road/, function (x, z) { B(x, .16, z, 16, .1, 3.6, hex('#1f2937')); for (var k = -3; k <= 3; k++) B(x + k * 2.1, .23, z, 1.1, .06, 3, hex('#f8fafc')); }],
    [/lava|volcano/, function (x, z) { B(x, 1.4, z, 4.6, 2.8, 4.6, hex('#44403c')); B(x, 3.2, z, 3, 1.2, 3, hex('#57534e')); B(x, 3.95, z, 1.9, .4, 1.9, hex('#ff5a00'), 0, 1); B(x + .4, 2.2, z + 2.1, .7, 2.6, .25, hex('#ff7b00'), 0, 1); }],
    [/snowman/, function (x, z) { B(x, .8, z, 1.7, 1.6, 1.7, hex('#ffffff')); B(x, 2.2, z, 1.15, 1.15, 1.15, hex('#ffffff')); B(x, 2.2, z + .62, .22, .22, .5, hex('#f97316')); B(x, 2.95, z, 1.25, .25, 1.25, hex('#111827')); }],
    [/seagull|bird/, function (x, z, ry, i) { for (var k = 0; k < 3; k++) { B(x + k * 2 - 2, 5 + k * .5, z, 1.1, .3, .5, hex('#ffffff'), k * .5, .1); B(x + k * 2 - 2, 5.05 + k * .5, z + .35, .4, .25, .4, hex('#fbbf24')); } }],
    [/dome|moon base/, function (x, z) { B(x, 1.1, z, 4.6, 2.2, 4.6, hex('#cbd5e1')); B(x, 2.7, z, 3.4, 1.1, 3.4, hex('#94a3b8')); B(x, 1.2, z + 2.36, 1.1, 2, .14, hex('#38bdf8'), 0, .4); }]
  ];
  var spots = [[-8.5, -8], [0, -9.2], [8.5, -8], [-9.5, -1], [9.5, -1], [-8.5, 6.5], [8.5, 6.5], [-3.5, -9.4], [4, 8.8]];
  var used = props.length ? props : ['blocky houses', 'trees', 'town fountain'];
  used.slice(0, 8).forEach(function (prop, i) {
    var p = prop.toLowerCase(), spot = spots[i % spots.length];
    var jx = (hash01(seed, i * 3 + 1) - .5) * 1.6, jz = (hash01(seed, i * 3 + 2) - .5) * 1.2;
    var ry = Math.atan2(-spot[0], -spot[1]);
    for (var bi = 0; bi < builders.length; bi++)
      if (builders[bi][0].test(p)) { builders[bi][1](spot[0] + jx, spot[1] + jz, ry, i); return; }
    // generic prop: crate stack + sign in palette colours
    B(spot[0], .8, spot[1], 2.2, 1.6, 2.2, pal[i % 3], ry);
    B(spot[0], 2, spot[1], 1.5, .9, 1.5, pal[(i + 1) % 3], ry + .5);
    B(spot[0], 3.1, spot[1], .18, 1.6, .18, hex('#78716c'));
    B(spot[0], 3.9, spot[1], 1.7, .8, .14, hex('#fef3c7'), ry, .15);
  });
  // scatter trees/lamps/rocks around edges for depth
  for (var e = 0; e < 10; e++) {
    var ang = e / 10 * Math.PI * 2 + hash01(seed, e + 50) * .4;
    var ex = Math.cos(ang) * 11.4, ez = Math.sin(ang) * 11.4;
    if (e % 3 === 0) lamp(ex, ez); else if (!beach && !lava) tree(ex, ez, mix(hex('#2f9e57'), pal[1], .35), null, false);
    else B(ex, .6, ez, 1.4, 1.2, 1.4, mix(pal[e % 3], hex('#9ca3af'), .5), ang);
  }
  if (night) for (var st = 0; st < 40; st++)
    B(-16 + hash01(seed, st + 200) * 32, 8 + hash01(seed, st + 300) * 7, -14 - hash01(seed, st + 400) * 6, .22, .22, .22, hex('#fef9c3'), 0, 1);
  // blocky cast placeholders centre stage
  character(-2.4, 2.2, .25, pal[0], pal[1], hex('#f5cd30'), 0);
  character(0, 1.2, 0, pal[2], hex('#2563eb'), hex('#f5cd30'), 1);
  character(2.4, 2.2, -.25, pal[1], hex('#dc2626'), hex('#f5cd30'), 2);
  return { boxes: boxes, dyn: dyn, sky: sky, night: night, seed: seed };
}

/* ---------- math ---------- */
function m4mul(a, b) { var o = new Float32Array(16); for (var c = 0; c < 4; c++) for (var r = 0; r < 4; r++) { var s = 0; for (var k = 0; k < 4; k++) s += a[k * 4 + r] * b[c * 4 + k]; o[c * 4 + r] = s; } return o; }
function perspective(fovy, asp, near, far, webgpu) {
  var f = 1 / Math.tan(fovy / 2), o = new Float32Array(16);
  o[0] = f / asp; o[5] = f;
  if (webgpu) { o[10] = far / (near - far); o[14] = far * near / (near - far); }
  else { o[10] = (far + near) / (near - far); o[14] = 2 * far * near / (near - far); }
  o[11] = -1; return o;
}
function viewMat(yaw, pitch, dist, tx, ty, tz) {
  var cy = Math.cos(yaw), sy = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);
  var ex = tx + dist * cp * sy, ey = ty + dist * sp, ez = tz + dist * cp * cy;
  var zx = ex - tx, zy = ey - ty, zz = ez - tz, zl = Math.hypot(zx, zy, zz); zx /= zl; zy /= zl; zz /= zl;
  var xx = zz, xy = 0, xz = -zx, xl = Math.hypot(xx, xy, xz) || 1; xx /= xl; xz /= xl;
  var yx = zy * xz - zz * xy, yy = zz * xx - zx * xz, yz = zx * xy - zy * xx;
  var o = new Float32Array(16);
  o[0] = xx; o[1] = yx; o[2] = zx; o[4] = xy; o[5] = yy; o[6] = zy; o[8] = xz; o[9] = yz; o[10] = zz;
  o[12] = -(xx * ex + xy * ey + xz * ez); o[13] = -(yx * ex + yy * ey + yz * ez); o[14] = -(zx * ex + zy * ey + zz * ez); o[15] = 1;
  return o;
}
var CUBE = (function () {
  var faces = [
    [[0, 0, 1], [-.5, -.5, .5], [.5, -.5, .5], [.5, .5, .5], [-.5, .5, .5]],
    [[0, 0, -1], [.5, -.5, -.5], [-.5, -.5, -.5], [-.5, .5, -.5], [.5, .5, -.5]],
    [[1, 0, 0], [.5, -.5, .5], [.5, -.5, -.5], [.5, .5, -.5], [.5, .5, .5]],
    [[-1, 0, 0], [-.5, -.5, -.5], [-.5, -.5, .5], [-.5, .5, .5], [-.5, .5, -.5]],
    [[0, 1, 0], [-.5, .5, .5], [.5, .5, .5], [.5, .5, -.5], [-.5, .5, -.5]],
    [[0, -1, 0], [-.5, -.5, -.5], [.5, -.5, -.5], [.5, -.5, .5], [-.5, -.5, .5]]];
  var v = [];
  faces.forEach(function (f) {
    [1, 2, 3, 1, 3, 4].forEach(function (idx) { v.push(f[idx][0], f[idx][1], f[idx][2], f[0][0], f[0][1], f[0][2]); });
  });
  return new Float32Array(v);
})();
function instanceData(boxes, t, seed) {
  var d = new Float32Array(boxes.length * 12);
  boxes.forEach(function (b, i) {
    var y = b.y;
    if (b.g) { var ph = parseInt(b.g.slice(4), 10) * 1.7; y += (wasm ? wasm.bounce(t, ph) : Math.abs(Math.sin(t * 3 + ph))) * .22; }
    d.set([b.x, y, b.z, b.ry, b.sx, b.sy, b.sz, b.e, b.c[0], b.c[1], b.c[2], 1], i * 12);
  });
  return d;
}

/* ---------- WebGPU renderer ---------- */
var WGSL = [
  'struct U { vp: mat4x4<f32>, sky: vec4<f32>, sun: vec4<f32> };',
  '@group(0) @binding(0) var<uniform> u: U;',
  'struct VSOut { @builtin(position) pos: vec4<f32>, @location(0) col: vec3<f32>, @location(1) fog: f32 };',
  '@vertex fn vs(@location(0) p: vec3<f32>, @location(1) n: vec3<f32>,',
  '  @location(2) off: vec4<f32>, @location(3) scl: vec4<f32>, @location(4) col: vec4<f32>) -> VSOut {',
  '  let c = cos(off.w); let s = sin(off.w);',
  '  let lp = p * scl.xyz;',
  '  let rp = vec3<f32>(lp.x * c + lp.z * s, lp.y, -lp.x * s + lp.z * c);',
  '  let wp = rp + off.xyz;',
  '  let rn = vec3<f32>(n.x * c + n.z * s, n.y, -n.x * s + n.z * c);',
  '  let diff = max(dot(rn, normalize(u.sun.xyz)), 0.0);',
  '  var out: VSOut;',
  '  out.pos = u.vp * vec4<f32>(wp, 1.0);',
  '  out.col = col.rgb * (0.42 + 0.68 * diff) + col.rgb * scl.w * 0.9;',
  '  out.fog = clamp((length(wp.xz) - 26.0) / 42.0, 0.0, 0.65);',
  '  return out; }',
  '@fragment fn fs(in: VSOut) -> @location(0) vec4<f32> {',
  '  return vec4<f32>(mix(in.col, u.sky.rgb, in.fog), 1.0); }'
].join('\n');
async function makeWebGPU(canvas) {
  if (!navigator.gpu) throw new Error('no webgpu');
  var adapter = await navigator.gpu.requestAdapter();
  if (!adapter) throw new Error('no adapter');
  var device = await adapter.requestDevice();
  var ctx = canvas.getContext('webgpu');
  if (!ctx) throw new Error('no ctx');
  var format = navigator.gpu.getPreferredCanvasFormat();
  ctx.configure({ device: device, format: format, alphaMode: 'opaque' });
  var mod = device.createShaderModule({ code: WGSL });
  var pipe = device.createRenderPipeline({
    layout: 'auto',
    vertex: { module: mod, entryPoint: 'vs', buffers: [
      { arrayStride: 24, attributes: [
        { shaderLocation: 0, offset: 0, format: 'float32x3' },
        { shaderLocation: 1, offset: 12, format: 'float32x3' }] },
      { arrayStride: 48, stepMode: 'instance', attributes: [
        { shaderLocation: 2, offset: 0, format: 'float32x4' },
        { shaderLocation: 3, offset: 16, format: 'float32x4' },
        { shaderLocation: 4, offset: 32, format: 'float32x4' }] }] },
    fragment: { module: mod, entryPoint: 'fs', targets: [{ format: format }] },
    primitive: { topology: 'triangle-list', cullMode: 'back' },
    depthStencil: { format: 'depth24plus', depthWriteEnabled: true, depthCompare: 'less' }
  });
  var cubeBuf = device.createBuffer({ size: CUBE.byteLength, usage: GPUBufferUsage.VERTEX | GPUBufferUsage.COPY_DST });
  device.queue.writeBuffer(cubeBuf, 0, CUBE);
  var uniBuf = device.createBuffer({ size: 96, usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST });
  var bind = device.createBindGroup({ layout: pipe.getBindGroupLayout(0),
    entries: [{ binding: 0, resource: { buffer: uniBuf } }] });
  var instBuf = null, instCap = 0, depthTex = null, dw = 0, dh = 0;
  return { kind: 'WebGPU', webgpu: true, draw: function (boxes, vp, sky, t, seed) {
    var data = instanceData(boxes, t, seed);
    if (!instBuf || data.byteLength > instCap) {
      if (instBuf) instBuf.destroy();
      instCap = Math.max(data.byteLength, 65536);
      instBuf = device.createBuffer({ size: instCap, usage: GPUBufferUsage.VERTEX | GPUBufferUsage.COPY_DST });
    }
    device.queue.writeBuffer(instBuf, 0, data);
    var uni = new Float32Array(24); uni.set(vp, 0);
    uni.set([sky[0], sky[1], sky[2], 1], 16); uni.set([.45, .85, .35, 0], 20);
    device.queue.writeBuffer(uniBuf, 0, uni);
    if (dw !== canvas.width || dh !== canvas.height) {
      if (depthTex) depthTex.destroy();
      dw = canvas.width; dh = canvas.height;
      depthTex = device.createTexture({ size: [dw, dh], format: 'depth24plus', usage: GPUTextureUsage.RENDER_ATTACHMENT });
    }
    var enc = device.createCommandEncoder();
    var pass = enc.beginRenderPass({
      colorAttachments: [{ view: ctx.getCurrentTexture().createView(),
        clearValue: { r: sky[0], g: sky[1], b: sky[2], a: 1 }, loadOp: 'clear', storeOp: 'store' }],
      depthStencilAttachment: { view: depthTex.createView(), depthClearValue: 1, depthLoadOp: 'clear', depthStoreOp: 'store' } });
    pass.setPipeline(pipe); pass.setBindGroup(0, bind);
    pass.setVertexBuffer(0, cubeBuf); pass.setVertexBuffer(1, instBuf);
    pass.draw(36, boxes.length); pass.end();
    device.queue.submit([enc.finish()]);
  }, destroy: function () { try { device.destroy(); } catch (e) {} } };
}

/* ---------- WebGL2 fallback ---------- */
function makeWebGL(canvas) {
  var gl = canvas.getContext('webgl2', { antialias: true });
  if (!gl) throw new Error('no webgl2');
  function sh(type, src) { var s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s)); return s; }
  var prog = gl.createProgram();
  gl.attachShader(prog, sh(gl.VERTEX_SHADER, [
    '#version 300 es',
    'layout(location=0) in vec3 p; layout(location=1) in vec3 n;',
    'layout(location=2) in vec4 off; layout(location=3) in vec4 scl; layout(location=4) in vec4 col;',
    'uniform mat4 vp; out vec3 vcol; out float vfog;',
    'void main(){ float c=cos(off.w), s=sin(off.w); vec3 lp=p*scl.xyz;',
    ' vec3 rp=vec3(lp.x*c+lp.z*s, lp.y, -lp.x*s+lp.z*c); vec3 wp=rp+off.xyz;',
    ' vec3 rn=vec3(n.x*c+n.z*s, n.y, -n.x*s+n.z*c);',
    ' float diff=max(dot(rn, normalize(vec3(.45,.85,.35))),0.0);',
    ' vcol=col.rgb*(0.42+0.68*diff)+col.rgb*scl.w*0.9;',
    ' vfog=clamp((length(wp.xz)-26.0)/42.0,0.0,0.65);',
    ' gl_Position=vp*vec4(wp,1.0); }'].join('\n')));
  gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, [
    '#version 300 es', 'precision mediump float;',
    'in vec3 vcol; in float vfog; uniform vec3 sky; out vec4 o;',
    'void main(){ o=vec4(mix(vcol,sky,vfog),1.0); }'].join('\n')));
  gl.linkProgram(prog);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error('link');
  var vao = gl.createVertexArray(); gl.bindVertexArray(vao);
  var cube = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, cube);
  gl.bufferData(gl.ARRAY_BUFFER, CUBE, gl.STATIC_DRAW);
  gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 24, 0);
  gl.enableVertexAttribArray(1); gl.vertexAttribPointer(1, 3, gl.FLOAT, false, 24, 12);
  var inst = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, inst);
  [2, 3, 4].forEach(function (loc, i) {
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 4, gl.FLOAT, false, 48, i * 16);
    gl.vertexAttribDivisor(loc, 1);
  });
  var vpLoc = gl.getUniformLocation(prog, 'vp'), skyLoc = gl.getUniformLocation(prog, 'sky');
  return { kind: 'WebGL fallback', webgpu: false, draw: function (boxes, vp, sky, t, seed) {
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.clearColor(sky[0], sky[1], sky[2], 1);
    gl.enable(gl.DEPTH_TEST); gl.enable(gl.CULL_FACE);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.useProgram(prog); gl.bindVertexArray(vao);
    gl.uniformMatrix4fv(vpLoc, false, vp); gl.uniform3fv(skyLoc, sky);
    gl.bindBuffer(gl.ARRAY_BUFFER, inst);
    gl.bufferData(gl.ARRAY_BUFFER, instanceData(boxes, t, seed), gl.DYNAMIC_DRAW);
    gl.drawArraysInstanced(gl.TRIANGLES, 0, 36, boxes.length);
  }, destroy: function () { var ext = gl.getExtension('WEBGL_lose_context'); if (ext) ext.loseContext(); } };
}

/* ---------- mount + orbit controls ---------- */
function mount(canvas, set, opts) {
  opts = opts || {};
  var scene = buildScene(set || {});
  var yaw = .65, pitch = .52, dist = 27, tx = 0, ty = 1.6, tz = 0;
  var auto = opts.autoRotate !== false, dead = false, renderer = null, raf = 0;
  var info = { renderer: 'starting…', wasm: false };
  function report() { if (opts.onInfo) opts.onInfo({ renderer: info.renderer, wasm: info.wasm, boxes: scene.boxes.length }); }
  loadWasm().then(function (ok) { info.wasm = ok; scene = buildScene(set || {}); report(); });
  (async function () {
    try { renderer = await makeWebGPU(canvas); }
    catch (e) { try { renderer = makeWebGL(canvas); } catch (e2) { info.renderer = '3D unavailable'; report(); return; } }
    info.renderer = renderer.kind; report(); frame();
  })();
  function resize() {
    var r = canvas.getBoundingClientRect(), dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.max(2, Math.round(r.width * dpr));
    canvas.height = Math.max(2, Math.round(r.height * dpr));
  }
  var t0 = performance.now();
  function frame() {
    if (dead || !renderer) return;
    resize();
    if (auto) yaw += .0035;
    var asp = canvas.width / Math.max(1, canvas.height);
    var vp = m4mul(perspective(.92, asp, .1, 120, renderer.webgpu), viewMat(yaw, pitch, dist, tx, ty, tz));
    try { renderer.draw(scene.boxes, vp, scene.sky, (performance.now() - t0) / 1000, scene.seed); }
    catch (e) { info.renderer = '3D error'; report(); return; }
    raf = requestAnimationFrame(frame);
  }
  var pointers = new Map(), pinchD = 0;
  canvas.style.touchAction = 'none';
  canvas.addEventListener('pointerdown', function (e) {
    canvas.setPointerCapture(e.pointerId);
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY, btn: e.button, shift: e.shiftKey });
  });
  canvas.addEventListener('pointermove', function (e) {
    var p = pointers.get(e.pointerId); if (!p) return;
    var dx = e.clientX - p.x, dy = e.clientY - p.y;
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY, btn: p.btn, shift: p.shift });
    if (pointers.size === 2) {
      var pts = Array.from(pointers.values());
      var d = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y);
      if (pinchD) dist = Math.min(55, Math.max(9, dist * pinchD / Math.max(20, d)));
      pinchD = d;
      tx -= dx * .02; ty = Math.min(8, Math.max(0, ty + dy * .02));
      return;
    }
    auto = false; if (opts.onInteract) opts.onInteract();
    if (p.btn === 2 || p.shift) { tx -= dx * .03; ty = Math.min(8, Math.max(0, ty + dy * .03)); }
    else { yaw -= dx * .008; pitch = Math.min(1.35, Math.max(.08, pitch + dy * .006)); }
  });
  function up(e) { pointers.delete(e.pointerId); if (pointers.size < 2) pinchD = 0; }
  canvas.addEventListener('pointerup', up); canvas.addEventListener('pointercancel', up);
  canvas.addEventListener('wheel', function (e) {
    e.preventDefault(); auto = false; if (opts.onInteract) opts.onInteract();
    dist = Math.min(55, Math.max(9, dist * (e.deltaY > 0 ? 1.1 : .9)));
  }, { passive: false });
  canvas.addEventListener('contextmenu', function (e) { e.preventDefault(); });
  return {
    setSet: function (next) { set = next; scene = buildScene(next || {}); report(); },
    setAutoRotate: function (v) { auto = !!v; },
    resetView: function () { yaw = .65; pitch = .52; dist = 27; tx = 0; ty = 1.6; tz = 0; },
    destroy: function () { dead = true; cancelAnimationFrame(raf); if (renderer) renderer.destroy(); }
  };
}
window.VicX3D = { mount: mount, buildScene: buildScene, loadWasm: loadWasm };
})();
