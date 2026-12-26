// node draw_window.js <window.html> <states.json>: draws every tab with every state, in a stub DOM.
// It finds what "node --check" can't: a field that changed name, a wrong call, "undefined" on screen.
const fs = require('fs'), vm = require('vm');
const html = fs.readFileSync(process.argv[2], 'utf8'), data = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const script = html.slice(html.indexOf('<script>') + 8, html.lastIndexOf('</script>'));
const stub = () => new Proxy(function () {}, {
  get: (t, k) => k in t && k !== 'name' && k !== 'length' ? t[k] : k === Symbol.toPrimitive ? () => '' : k === 'then' ? undefined : (t[k] = stub()),
  set: (t, k, v) => (Object.defineProperty(t, k, { value: v, writable: true, configurable: true }), true),
  apply: () => stub(), construct: () => stub() });
const failures = [];
const expect = (ok, what) => { if (!ok) failures.push(what); };
(async () => {
  for (const [name, S] of Object.entries(data.states)) {
    const els = {}, el = () => ({ innerHTML: '', textContent: '', value: '', title: '', style: {}, dataset: {}, setAttribute() {}, focus() {}, querySelector: () => null,
      classList: { add() {}, remove() {} }, getBoundingClientRect: () => ({ width: 800, height: 500 }), getContext: () => stub(), setSelectionRange() {}, matches: () => false });
    const ctx = { console, setTimeout, JSON, Math, Object, Array, Set, Map, String, Number, RegExp, decodeURIComponent, encodeURIComponent,
      document: { getElementById: i => els[i] ??= el(), querySelectorAll: () => [], querySelector: () => null, addEventListener() {}, activeElement: null, hidden: false,
        documentElement: {}, body: el(), createTreeWalker: () => ({ nextNode: () => false }), createElement: el },
      window: { addEventListener() {}, devicePixelRatio: 1 }, location: { hash: '', reload() {} }, history: { replaceState() {} }, NodeFilter: { SHOW_TEXT: 4 }, navigator: {},
      EventSource: class { constructor(url) { expect(url === '/api/eventos', `listens on ${url}`); } },
      fetch: async (u, o) => {
        if (o?.method === 'POST') expect(o.headers['X-Gremlin'] === '1', `${u} sent without the header the server asks for`);
        return { ok: true, json: async () => (u === '/api/arvore' ? data.tree : S) };
      } };
    vm.createContext(ctx);
    vm.runInContext(script, ctx);
    await vm.runInContext('puxar()', ctx).catch(e => failures.push(`${name} load: ${e.message}`));
    await vm.runInContext("enviar({a:'visto'})", ctx).catch(e => failures.push(`${name} send: ${e.message}`));
    for (const tab of vm.runInContext('Object.keys(ABAS)', ctx)) {
      try {
        vm.runInContext(`aba='${tab}';desenhar()`, ctx);
        await vm.runInContext('montarArvore()', ctx);
        const bad = els.main.innerHTML.match(/.{0,60}(\bundefined\b|\bNaN\b|\[object Object\]).{0,40}/);
        if (bad) failures.push(`${name} ${tab} shows: ${bad[0]}`);
        if (!els.main.innerHTML) failures.push(`${name} ${tab} is empty`);
      } catch (e) { failures.push(`${name} ${tab}: ${e.message}`); }
    }
  }
  console.log([...new Set(failures)].join('\n'));
  process.exit(failures.length ? 1 : 0);
})();
