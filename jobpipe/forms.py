"""Read any application form into a list of fields, and fill one field."""
import asyncio, re

from .answers import pick
from .common import norm

# Tags every control with data-jp and returns one record per question.
SCAN = r"""
() => {
  const txt = n => (n ? (n.innerText || n.textContent || '') : '').replace(/\s+/g, ' ').trim();
  const vis = el => { const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const tag = el => { if (!el.dataset.jp) { window.__jp = (window.__jp || 0) + 1; el.dataset.jp = window.__jp; } return el.dataset.jp; };
  const BOX = '.application-question, .ashby-application-form-field-entry, [class*="_fieldEntry_"], fieldset, [role="group"], [role="radiogroup"], [data-automation-id^="formField"], .field-wrapper';
  const own = el => {
    if (el.getAttribute('aria-label')) return el.getAttribute('aria-label');
    const by = el.getAttribute('aria-labelledby');
    if (by) { const t = by.split(' ').map(i => txt(document.getElementById(i))).join(' ').trim(); if (t) return t; }
    if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) return txt(l); }
    return txt(el.closest('label'));
  };
  const question = el => {
    const box = el.closest(BOX); if (!box) return '';
    return txt(box.querySelector('legend, .application-label, .ashby-application-form-question-title') || box.querySelector('label'));
  };
  // A block with several boxes (education: school, degree, start and end dates) names each box on a label next to it,
  // while the question above is only the block's title. Month and year boxes are told apart by their first entry.
  const controls = box => box.querySelectorAll('input:not([type="hidden"]), select, textarea, button[aria-haspopup="listbox"]').length;
  const near = el => {
    const box = el.closest(BOX); if (!box || controls(box) < 3) return '';
    for (let n = el.parentElement; n && n !== box; n = n.parentElement) {
      const l = [...n.children].find(c => c.tagName === 'LABEL' && !c.contains(el));
      if (l && txt(l)) {
        const first = el.tagName === 'SELECT' ? txt(el.options[0]) : '';
        const part = /^(month|year|day)\b/i.exec(first);
        return txt(l) + (part ? ' ' + part[1] : '');
      }
    }
    return '';
  };
  const starred = s => /[*✱]|\(required\)/i.test(s);
  const req = (el, label) => el.required || el.getAttribute('aria-required') === 'true' || starred(label)
    || !!el.closest('.application-question')?.querySelector('.required')
    || /required/i.test(el.closest(BOX)?.querySelector('legend, .ashby-application-form-question-title, label')?.className || '');
  const out = [], seen = new Set(), skip = new Set();

  // Yes/No button pairs (Ashby).
  document.querySelectorAll('.ashby-application-form-field-entry').forEach(box => {
    const b = [...box.querySelectorAll('button')].filter(x => /^(yes|no)$/i.test(txt(x)));
    if (b.length === 2) {
      const label = txt(box.querySelector('label'));
      box.querySelectorAll('input').forEach(i => skip.add(i));
      out.push({ id: tag(box), type: 'buttons', label, options: b.map(txt), required: true,
                 filled: b.some(x => x.getAttribute('aria-pressed') === 'true' || /active|selected/i.test(x.className)) });
    }
  });

  document.querySelectorAll('input, textarea, select, button[aria-haspopup="listbox"]').forEach(el => {
    if (skip.has(el) || el.disabled) return;
    const t = (el.getAttribute('type') || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'reset', 'image', 'search', 'password'].includes(t)) return;
    if (el.name && /recaptcha|captcha/i.test(el.name)) return;
    if (t === 'file') {
      const label = (own(el) + ' ' + question(el) + ' ' + (el.id || '') + ' ' + (el.name || '')).trim();
      out.push({ id: tag(el), type: 'file', label, options: [], required: req(el, label), filled: el.files.length > 0,
                 hint: txt(el.closest(BOX) || el.parentElement?.parentElement).slice(0, 200) });  // upload widgets are often unlabelled
      return;
    }
    if (t === 'radio' || t === 'checkbox') {
      // "Select all that apply" lists often give every box its own name: group those by their container.
      const box = el.closest(BOX);
      const siblings = box ? [...box.querySelectorAll(`input[type="${t}"]`)] : [];
      const boxed = t === 'checkbox' && siblings.length > 1;
      const key = boxed ? box : el.name ? t + ':' + el.name : (box || el);
      const group = boxed ? siblings
        : el.name ? [...document.querySelectorAll(`input[type="${t}"][name="${CSS.escape(el.name)}"]`)]
        : [...(box || el.parentElement).querySelectorAll(`input[type="${t}"]`)];
      if (seen.has(key)) return; seen.add(key);
      const options = group.map(g => own(g) || g.value);
      let q = question(el);
      if (!q || (group.length === 1 && (q === options[0] || (box && controls(box) >= 3)))) q = options[0];
      out.push({ id: tag(el), ids: group.map(tag), type: t, label: q, options,
                 required: req(el, q) || group.some(g => g.required), filled: group.some(g => g.checked),
                 hint: txt(box).slice(0, 1500) });  // the fine print an "I confirm" box refers to
      return;
    }
    const combo = el.getAttribute('role') === 'combobox' || /select__input|location-input/.test(el.className);
    const listbox = el.tagName === 'BUTTON';
    if (!vis(el) && t !== 'select' && !combo) return;
    if (el.getAttribute('tabindex') === '-1' && el.getAttribute('aria-hidden') === 'true') return;
    let label = (listbox ? question(el) : own(el)) || near(el) || question(el) || el.placeholder || el.name || '';
    const options = t === 'select' ? [...el.options].filter(o => o.value !== '').map(o => txt(o)) : [];
    let filled = !!el.value;
    if (t === 'select') filled = el.selectedIndex > 0 && el.value !== '';
    if (combo) filled = filled || !!el.closest('.select__control, .select')?.querySelector('.select__single-value, .select__multi-value');
    if (listbox) filled = !/select one/i.test(txt(el));
    out.push({ id: tag(el), type: listbox ? 'listbox' : combo ? 'combobox' : t === 'select' ? 'select' : t,
               label, options, required: req(el, label), filled,
               hint: txt(el.closest('.ashby-application-form-field-entry, .application-question, .field-wrapper')?.querySelector('[class*="description"]')) });
  });
  return out;
}
"""

OPTION = '[role="option"]:visible, .select__option:visible, .dropdown-results > div:visible'


def loc(frame, fid):
    return frame.locator(f'[data-jp="{fid}"]')


async def scan(frame):
    return await frame.evaluate(SCAN)


async def _release_focus(frame):
    await frame.evaluate("() => document.activeElement && document.activeElement.blur()")


async def _open(el):
    await el.click()
    try:
        await el.press("ArrowDown", timeout=1000)  # some lists only open from the keyboard
    except Exception:
        pass


async def _options(frame, wait=2.5):
    items = frame.locator(OPTION)
    for _ in range(int(wait / 0.25)):
        if await items.count():
            break
        await asyncio.sleep(0.25)
    return [(await t).strip() for t in [items.nth(i).inner_text() for i in range(min(await items.count(), 300))]]


async def combo_options(frame, field):
    el = loc(frame, field["id"])
    await _open(el)
    options = await _options(frame, 1.5)
    await el.press("Escape")
    return options


async def choose(frame, field, value):
    """Open a custom dropdown and click the option matching value. False if nothing matches."""
    el = loc(frame, field["id"])
    await _open(el)
    options = await _options(frame, 1.0)
    target = pick(options, value)
    if not target and field["type"] == "combobox":
        # Searchable or remote lists (school, city): type, then take the closest hit; shorten if nothing matches.
        query = str(value).split(",")[0]
        words = set(norm(query).split())
        for attempt in (query, " ".join(query.split()[:3])):
            await el.fill("")
            await el.press_sequentially(attempt[:40], delay=15)
            await asyncio.sleep(0.8)
            options = await _options(frame, 3)
            close = sorted((o for o in options if words <= set(norm(o).split())), key=len)
            target = pick(options, value) or next(iter(close), None)
            if target:
                break
    if target:
        await frame.locator(OPTION).nth(options.index(target)).click()
        await asyncio.sleep(0.4)
        await _release_focus(frame)  # or the next field's text lands in this box
        return True
    await el.press("Escape")
    return False


async def fill(frame, field, value):
    el, kind = loc(frame, field["id"]), field["type"]
    if kind == "file":
        await el.set_input_files(value)
    elif kind == "select":
        await el.select_option(label=value)
    elif kind in ("radio", "checkbox"):
        wanted = value if isinstance(value, list) else [value]
        for fid, option in zip(field["ids"], field["options"]):
            if option in wanted or value is True:
                box = loc(frame, fid)
                if not await box.is_checked():
                    try:
                        await box.check(timeout=2000)
                    except Exception:
                        await box.evaluate("e => e.click()")
    elif kind == "buttons":
        await el.locator("button", has_text=re.compile(f"^{re.escape(value)}$", re.I)).click()
    elif kind in ("combobox", "listbox"):
        return await choose(frame, field, value)
    else:
        text = str(value)
        if kind == "number":
            text = re.sub(r"[^\d.]", "", text)
        if kind == "date" and not re.fullmatch(r"\d{4}-\d\d-\d\d", text):
            return False
        iso = re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)", text)
        if iso and kind != "date":  # date pickers read ISO dates as UTC and show the day before
            text = f"{iso[2]}/{iso[3]}/{iso[1]}"
        for _ in range(2):
            await _release_focus(frame)
            await el.fill(text)
            await asyncio.sleep(0.2)
            if await el.input_value():  # read back: the text must be in this box, not a neighbour
                return True
        return False
    return True
