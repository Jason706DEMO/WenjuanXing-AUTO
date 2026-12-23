async ({ feedback, timing }) => {
  // 问卷星整页填表脚本：覆盖量表题、多选题（跳过“其他”项）、下拉题、简答题、矩阵单选与普通单选
  const stat = {
    rates: 0,
    checks: 0,
    radios: 0,
    selects: 0,
    texts: 0,
    otherSkipped: 0,
    answered: 0,
    elapsedMs: 0,
  };
  const blocks = [...document.querySelectorAll('.field')].filter(b => b.offsetParent !== null);
  const started = performance.now();
  const sleep = ms => new Promise(resolve => setTimeout(resolve, Math.max(0, ms)));
  const between = (lo, hi) => lo + Math.random() * Math.max(0, hi - lo);
  const pause = (lo, hi) => sleep(between(lo, hi));
  const shuffle = arr => {
    const a = [...arr];
    for (let i = a.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [a[i], a[j]] = [a[j], a[i]];
    }
    return a;
  };

  const readQuestion = async b => {
    try {
      b.scrollIntoView({ behavior: 'smooth', block: 'center' });
    } catch (_) {}
    await pause(timing.read_min, timing.read_max);
    if (Math.random() < timing.pause_chance) {
      await pause(timing.pause_min, timing.pause_max);
    }
  };

  const afterClick = () => pause(timing.click_min, timing.click_max);
  let textIdx = 0;

  for (const b of blocks) {
    // 第 1 题由配额逻辑处理
    if (b.getAttribute('topic') === '1') continue;

    // 1. 量表评分题（兼容多行矩阵量表 tr[tp="d"] + a.rate-offlarge 与单行/NPS 量表 a.rate-off）
    const rates = [...b.querySelectorAll('a.rate-offlarge, a.rate-off, a.rate-onlarge, a.rate-on')]
      .filter(n => n.offsetParent !== null);
    if (rates.length) {
      const rateRows = new Map();
      for (const node of rates) {
        const row = node.closest('tr[tp="d"], tr, ul[tp="d"]') || b;
        if (!rateRows.has(row)) rateRows.set(row, []);
        rateRows.get(row).push(node);
      }
      let didRead = false;
      let rowAnswered = false;
      for (const [row, rowRates] of rateRows.entries()) {
        if (rowRates.some(n => /rate-on/.test(n.className || ''))) continue;
        if (!didRead) {
          await readQuestion(b);
          didRead = true;
        } else {
          try {
            row.scrollIntoView({ behavior: 'smooth', block: 'center' });
          } catch (_) {}
          await pause(Math.min(timing.read_min, 250), Math.min(timing.read_max, 650));
        }
        const clickable = rowRates.filter(n => !/rate-on/.test(n.className || ''));
        const pool = clickable.length ? clickable : rowRates;
        pool[Math.floor(Math.random() * pool.length)].click();
        stat.rates++;
        rowAnswered = true;
        await afterClick();
      }
      if (rowAnswered) stat.answered++;
      continue;
    }

    // 2. 多选题（跳过带输入框的“其他”项，并避免将互斥项与普通项同时选中）
    const boxes = [...b.querySelectorAll('.ui-checkbox')].filter(n => n.offsetParent !== null);
    if (boxes.length) {
      const usable = boxes.filter(x => {
        const inp = x.querySelector('input[type=checkbox]');
        return inp && !inp.getAttribute('rel') && !x.querySelector('input.OtherText');
      });
      stat.otherSkipped += boxes.length - usable.length;
      if (!boxes.some(x => {
        const i = x.querySelector('input[type=checkbox]');
        return i && i.checked;
      })) {
        await readQuestion(b);
        const isExclusive = x => /请勿选择其他|互斥|以上都没有|以上均无|暂无需要改进|无需改进/.test(
          (x.innerText || x.textContent || '')
        );
        const pool = usable.length ? usable : boxes;
        const normalPool = pool.filter(x => !isExclusive(x));
        const activePool = normalPool.length ? normalPool : pool;
        const n = Math.min(activePool.length, 1 + Math.floor(Math.random() * 3));
        const idx = shuffle([...activePool.keys()]).slice(0, n);
        for (const i of idx) {
          const a = activePool[i].querySelector('a.jqcheck');
          if (a) {
            a.click();
            stat.checks++;
            await afterClick();
          }
        }
        stat.answered++;
      }
      continue;
    }

    // 3. 下拉选择题
    const selects = [...b.querySelectorAll('select')].filter(n => n.offsetParent !== null);
    if (selects.length && !b.querySelector('input[type=radio], input[type=checkbox]')) {
      for (const s of selects) {
        const isValidOpt = o => o && !o.disabled && o.value && o.value !== '0' && !/请选择/.test(o.text || '');
        const curOpt = s.options[s.selectedIndex];
        const opts = [...s.options].filter(isValidOpt);
        if (opts.length && !isValidOpt(curOpt)) {
          await readQuestion(b);
          const chosen = opts[Math.floor(Math.random() * opts.length)];
          s.value = chosen.value;
          s.dispatchEvent(new Event('change', { bubbles: true }));
          stat.selects++;
          stat.answered++;
          await afterClick();
        }
      }
      continue;
    }

    // 4. 简答 / 填空题（逐字输入）
    const ts = [...b.querySelectorAll('textarea, input[type=text]')]
      .filter(n => n.offsetParent !== null && !n.classList.contains('OtherText'));
    if (ts.length && !b.querySelector('input[type=radio], input[type=checkbox]')) {
      for (const t of ts) {
        if (!(t.value || '').trim()) {
          await readQuestion(b);
          const answer = (feedback.length ? feedback[textIdx % feedback.length] : '') || '';
          textIdx++;
          t.focus();
          t.value = '';
          for (const ch of answer) {
            t.value += ch;
            t.dispatchEvent(new Event('input', { bubbles: true }));
            await pause(timing.text_key_min, timing.text_key_max);
          }
          t.dispatchEvent(new Event('change', { bubbles: true }));
          t.dispatchEvent(new Event('blur', { bubbles: true }));
          stat.texts++;
          stat.answered++;
          await afterClick();
        }
      }
      continue;
    }

    // 5. 矩阵单选题
    const radioInputs = [...b.querySelectorAll('input[type=radio]')].filter(inp => {
      const container = inp.closest('td, .ui-radio, .jqradiowrapper, tr');
      return container ? container.offsetParent !== null : inp.offsetParent !== null;
    });
    const radioGroups = new Map();
    for (const inp of radioInputs) {
      const name = inp.getAttribute('name') || '';
      if (!radioGroups.has(name)) radioGroups.set(name, []);
      const container = inp.closest('td, .ui-radio, .jqradiowrapper');
      const target = (container && container.querySelector('a.jqradio')) || inp;
      radioGroups.get(name).push({ inp, target });
    }
    if (radioGroups.size > 1) {
      let rowAnswered = false;
      for (const group of radioGroups.values()) {
        if (group.some(g => g.inp.checked)) continue;
        const pick = group[Math.floor(Math.random() * group.length)];
        await readQuestion(pick.target.closest('tr') || b);
        pick.target.click();
        stat.radios++;
        rowAnswered = true;
        await afterClick();
      }
      if (rowAnswered) stat.answered++;
      continue;
    }

    // 6. 普通单选题（优先跳过带输入框的“其他”项）
    const radioWraps = [...b.querySelectorAll('.ui-radio')].filter(n => n.offsetParent !== null);
    const rs = [...b.querySelectorAll('a.jqradio')].filter(n => n.offsetParent !== null);
    if (rs.length && !b.querySelector('input[type=radio]:checked')) {
      let pool = rs;
      if (radioWraps.length) {
        const usableRadios = radioWraps
          .filter(x => {
            const inp = x.querySelector('input[type=radio]');
            return inp && !inp.getAttribute('rel') && !x.querySelector('input.OtherText');
          })
          .map(x => x.querySelector('a.jqradio'))
          .filter(n => n && n.offsetParent !== null);
        if (usableRadios.length) pool = usableRadios;
      }
      await readQuestion(b);
      pool[Math.floor(Math.random() * pool.length)].click();
      stat.radios++;
      stat.answered++;
      await afterClick();
    }
  }

  stat.elapsedMs = Math.round(performance.now() - started);
  return stat;
}
