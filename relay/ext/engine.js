/*
 * Relay routing engine (plain JavaScript, no packages). Works as a browser content script and in node.
 *
 * A line-by-line port of Relay's Python routing (learning.categorize / needs_context / confidence / effort_for,
 * hooks/route_hook.plan_options / decide_ask_mode / lean_ok, turn_cost prices). All rules and numbers come from
 * policy.json, which relay/export_policy.py writes from the Python source: edit the Python, not this file's data.
 *
 *   RelayEngine.setPolicy(policyObject)   once, before plan() (the content script fetches policy.json)
 *   RelayEngine.plan(text, ctx)           -> { rec, options, category, why, ask, ... }
 *
 * ctx = { first: bool, current: "haiku"|"sonnet"|"opus", chatTokens: number, attachments: number,
 *         lastModel: string|null }
 * result = { rec: "haiku"|"sonnet"|"opus"|null, ask: bool, category, why,
 *            options: { haiku|sonnet|opus: { conf, effort, cost, lean, checks } },
 *            planRec, needsContext, stuck, big, stakes, policyVersion }
 * rec is the model Relay picks for this message (null: leave it on the current model). plan() never throws.
 * No network, no storage, no DOM.
 */
(function (root) {
  'use strict';

  var P = null;      // the policy
  var C = null;      // compiled regexes
  var SPACE = null;  // Set of whitespace code points (Python str.isspace)
  var SURR = /[\ud800-\udfff]/;

  // ---------------------------------------------------------------- Python-compatible string helpers

  function isSpaceCode(c) { return SPACE.has(c); }

  function cpLen(s) {
    if (!SURR.test(s)) return s.length;
    var n = 0;
    for (var ch of s) { n++; }  // eslint-disable-line no-unused-vars
    return n;
  }

  function cpSlice(s, a, b) {
    if (!SURR.test(s)) return s.slice(a, b);
    return Array.from(s).slice(a, b).join('');
  }

  function pyStrip(s) {
    var a = 0, b = s.length;
    while (a < b && isSpaceCode(s.charCodeAt(a))) a++;
    while (b > a && isSpaceCode(s.charCodeAt(b - 1))) b--;
    return (a === 0 && b === s.length) ? s : s.slice(a, b);
  }

  function wordCount(s) {  // len(s.split())
    var n = 0, inWord = false;
    for (var i = 0; i < s.length; i++) {
      var sp = isSpaceCode(s.charCodeAt(i));
      if (!sp && !inWord) { n++; inWord = true; } else if (sp) { inWord = false; }
    }
    return n;
  }

  function pyRound(x, d) { return Number(x.toFixed(d)); }

  // ---------------------------------------------------------------- orchestrate.strip_added

  // The sentences "Add to my message" appends (the first one optional), with any whitespace between their words, so
  // Relay never routes on its own words. Whitespace is Python's list from the policy, not JavaScript's \s.
  function addedRegex(added, space) {
    var gap = '[' + space.map(function (c) { return '\\u' + ('000' + c.toString(16)).slice(-4); }).join('') + ']+';
    function words(s) { return s.split(' ').map(function (w) { return w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); }).join(gap); }
    return new RegExp('(?:' + words(added.first) + gap + ')?' + words(added.how), 'g');
  }

  function stripAdded(s) {
    if (!C.added || s.indexOf('subagents') < 0) return s;   // one word of them: skips the search on most messages
    var out = s.replace(C.added, '');
    if (out === s) return s;
    var b = out.length;
    while (b > 0 && isSpaceCode(out.charCodeAt(b - 1))) b--;
    return out.slice(0, b);
  }

  // ---------------------------------------------------------------- policy compilation

  function rxOf(spec) {
    return { re: new RegExp(spec.src, spec.flags), g: new RegExp(spec.src, spec.flags + 'g') };
  }

  function test(r, s) { return r.re.test(s); }

  // Python's finditer: the distinct lower-cased matches, stopping at `limit` distinct ones.
  function distinctHits(r, s, limit) {
    var g = r.g, seen = new Set(), m;
    g.lastIndex = 0;
    while ((m = g.exec(s)) !== null) {
      if (m[0] === '') g.lastIndex++;
      seen.add(m[0].toLowerCase());
      if (seen.size >= limit) break;
    }
    return seen.size;
  }

  function countMatches(r, s, limit) {  // len(findall), stopping once `limit` is reached
    var g = r.g, n = 0, m;
    g.lastIndex = 0;
    while ((m = g.exec(s)) !== null) {
      if (m[0] === '') g.lastIndex++;
      n++;
      if (limit && n >= limit) break;
    }
    return n;
  }

  function setPolicy(policy) {
    var cz = policy.categorize, nc = policy.needs_context, ef = policy.effort, st = policy.stakes, rt = policy.route;
    var c = { rules: {}, categorize: {}, nc: {}, effort: {}, stakes: {}, route: {} };
    SPACE = new Set(policy.space);
    if (policy.added) c.added = addedRegex(policy.added, policy.space);  // an older policy has none
    Object.keys(cz.rules).forEach(function (cat) {
      c.rules[cat] = cz.rules[cat].map(function (r) { return { re: rxOf(r.re), w: r.w }; });
    });
    ['word_re', 'dev_re', 'skill_cmd_re', 'calc_re', 'number_re', 'fallback_pc_re'].forEach(function (k) {
      c.categorize[k] = rxOf(cz[k]);
    });
    if (cz.med_word_re) c.categorize.med_word_re = rxOf(cz.med_word_re);
    c.medWordFrom = new Set(cz.med_word_from || []);
    c.chatWords = new Set(cz.chat_words);
    c.weakWhenDev = new Set(cz.weak_when_dev.map(function (p) { return p[0] + '#' + p[1]; }));
    c.lightForSkill = new Set(cz.light_for_skill);
    ['path_re', 'err_re', 'start_follow_re', 'ref_re', 'pc_re', 'act_re', 'act_personal_re', 'inline_content_re',
      'doc_re', 'act_verb_re'].forEach(function (k) { c.nc[k] = rxOf(nc[k]); });
    ['think_re', 'stuck_re'].forEach(function (k) { c.effort[k] = rxOf(ef[k]); });
    ['stakes_re', 'attach_re'].forEach(function (k) { c.stakes[k] = rxOf(st[k]); });
    ['legal_re', 'med_risk_re', 'crisis_re', 'serious_re', 'building_re'].forEach(function (k) {
      if (st[k]) c.stakes[k] = rxOf(st[k]);
    });
    ['follow_re', 'skill_work_re'].forEach(function (k) { c.route[k] = rxOf(rt[k]); });
    c.hardTypes = new Set(ef.hard_types);
    c.lightTypes = new Set(ef.light_types);
    c.leanThink = new Set(ef.lean_think_types);
    c.leanTypes = new Set(rt.lean_types);
    c.bigCats = new Set(st.big_categories);
    P = policy;
    C = c;
    warmUp();
  }

  // Regexes compile on first use (about 100 ms for all of them): do it now, while the page is loading, so the
  // first answer after he starts typing is as fast as the rest.
  function warmUp() {
    var texts = [
      'hi', 'yes do it',
      'Fix the error in C:\a\b.py: Traceback (most recent call last) on my pc, it is still not working, think carefully ' +
        'step by step, then summarise this pdf, translate it to hindi, rewrite the cover letter, and build me a dcf for the app. ' +
        '/street-read-fast what is the latest news today? ' + 'word '.repeat(80),
      'what is 12 / 4 plus 7 and the ev/ebitda from 100, 20 and 5'
    ];
    // V8 compiles a regex separately for Latin-1 and for wider strings, so warm both kinds.
    texts.push('मुझे ' + texts[2], 'मुझे hi');
    try {
      for (var i = 0; i < texts.length; i++) {
        plan(texts[i], { first: true });
        plan(texts[i], { first: false, lastModel: 'haiku', chatTokens: 120000, attachments: 3 });
      }
    } catch (e) { /* plan() never throws; nothing to do */ }
  }

  // ---------------------------------------------------------------- learning.categorize

  function categorize(text) {
    if (typeof text !== 'string') return 'chat';
    var cz = P.categorize, lim = cz.limits;
    text = pyStrip(stripAdded(text));
    if (!text) return 'chat';
    if (looksSeriousMedical(text)) return 'legal_medical';
    var tl = cpLen(text);
    var words = cpSlice(text, 0, lim.word_scan).toLowerCase().match(C.categorize.word_re.g) || [];
    if (tl <= lim.chat_len && words.length && words.length <= lim.chat_words &&
        words.every(function (w) { return C.chatWords.has(w); })) return 'chat';
    if (tl > lim.max_head + lim.max_tail) {
      text = cpSlice(text, 0, lim.max_head) + ' ' + cpSlice(text, -lim.max_tail);
      tl = cpLen(text);
    }
    var best = 'chat', bestScore = 0, bestNeg = 0;
    var dev = test(C.categorize.dev_re, cpSlice(text, 0, lim.dev_scan));
    var cats = Object.keys(C.rules);
    for (var k = 0; k < cats.length; k++) {
      var cat = cats[k], rules = C.rules[cat], score = 0;
      for (var i = 0; i < rules.length; i++) {
        if (dev && C.weakWhenDev.has(cat + '#' + i)) continue;
        score += rules[i].w * distinctHits(rules[i].re, text, lim.max_distinct_hits);
      }
      if (score) {
        var neg = -cz.priority.indexOf(cat);
        if (score > bestScore || (score === bestScore && neg > bestNeg)) { best = cat; bestScore = score; bestNeg = neg; }
      }
    }
    if (best === 'finance_valuation' && wordCount(text) <= lim.calc_words && test(C.categorize.calc_re, text) &&
        countMatches(C.categorize.number_re, text, lim.calc_numbers) >= lim.calc_numbers) return 'analysis_reasoning';
    if (test(C.categorize.skill_cmd_re, text) && C.lightForSkill.has(best)) return 'deliverable';
    if (C.categorize.med_word_re && C.medWordFrom.has(best) && !dev && test(C.categorize.med_word_re, text)) {
      return 'legal_medical';
    }
    if (best === 'chat' && C.stakes.building_re && test(C.stakes.building_re, text)) return 'coding_agentic';
    if (best === 'chat' && tl >= lim.fallback_len) {
      if (test(C.categorize.fallback_pc_re, text)) return 'coding_agentic';
      if (text.indexOf('?') >= 0) return 'factual_qa';
      if (wordCount(text) >= lim.fallback_words) return 'analysis_reasoning';
    }
    return best;
  }

  // ---------------------------------------------------------------- learning.needs_context

  function needsContext(text, firstInSession) {
    if (typeof text !== 'string') return false;
    var n = P.needs_context;
    var t = pyStrip(text);
    if (!t) return false;
    if (cpLen(t) > n.max_head + n.max_tail) t = cpSlice(t, 0, n.max_head) + ' ' + cpSlice(t, -n.max_tail);
    var head = cpSlice(t, 0, n.head);
    if (test(C.nc.err_re, t) || test(C.nc.path_re, t)) return true;
    var pc = test(C.nc.pc_re, t), act = test(C.nc.act_re, t);
    if (pc && act && test(C.nc.act_personal_re, t)) return true;
    if (pc && test(C.nc.act_verb_re, t)) return true;
    var words = wordCount(t);
    if (firstInSession) {
      if (words <= n.first_short_words && test(C.nc.start_follow_re, head)) return true;
      if (test(C.nc.doc_re, t) && !test(C.nc.inline_content_re, t)) return true;
      return false;
    }
    if (words <= n.later_short_words) return true;
    if (test(C.nc.start_follow_re, head) || test(C.nc.ref_re, head)) return true;
    return pc || act;
  }

  // ---------------------------------------------------------------- learning stakes / big / stuck / effort

  function looksHighStakes(text, attachments) {
    var t = String(text);
    return test(C.stakes.stakes_re, t) || countMatches(C.stakes.attach_re, t, P.stakes.attach_min) >= P.stakes.attach_min;
  }

  // Owner, 28 Nov 2026: an emergency, a dangerous symptom or a crisis statement gets Opus.
  function looksSeriousMedical(text) {
    var s = C.stakes, n = P.needs_context;
    if (!s.crisis_re || !s.serious_re || !s.building_re) return false;  // an older policy
    var t = pyStrip(String(text));
    if (test(s.crisis_re, t)) return true;
    if (cpLen(t) > n.max_head + n.max_tail) t = cpSlice(t, 0, n.max_head) + ' ' + cpSlice(t, -n.max_tail);
    return test(s.serious_re, t) && !test(s.building_re, t);
  }

  // Owner, 28 Nov 2026: a short medical question with nothing legal or risky in it is offered Sonnet first.
  function looksShortMedical(text) {
    var t = String(text), n = wordCount(t);
    if (!C.stakes.legal_re || !C.stakes.med_risk_re) return false;  // an older policy: keep Opus
    return n > 0 && n <= P.stakes.short_medical_words && !test(C.stakes.legal_re, t) &&
      !test(C.stakes.med_risk_re, t) && !looksHighStakes(t) && !looksSeriousMedical(t);
  }

  function looksBig(text, category) {
    return wordCount(String(text)) > P.stakes.big_words && C.bigCats.has(category);
  }

  function looksStuck(text) { return test(C.effort.stuck_re, String(text)); }

  function effortFor(model, category, text, lean) {
    var ef = P.effort;
    if (lean) return ef.levels[C.leanThink.has(category) ? ef.lean_level_think : ef.lean_level_other];
    var level = Object.prototype.hasOwnProperty.call(ef.base, model) ? ef.base[model] : 1;
    var s = stripAdded(String(text)), words = wordCount(s);
    if (C.hardTypes.has(category) && (words > ef.long_words || looksStuck(s))) level += 1;
    if (C.lightTypes.has(category)) level -= 1;
    if (words > ef.huge_words || test(C.effort.think_re, s)) level += 1;
    // v4 P1: Haiku stops at low, Opus at high (an older policy without cap_opus keeps the old cap).
    var cap = model === 'haiku' ? ef.cap_haiku : (model === 'opus' && ef.cap_opus !== undefined) ? ef.cap_opus : ef.cap_other;
    return ef.levels[Math.max(0, Math.min(cap, level))];
  }

  // ---------------------------------------------------------------- learning.confidence

  function confidence(category, words, lean, stakes, shortMedical) {
    var cf = P.confidence;
    var decider = cf.decider_defaults[category] || 'sonnet';
    var prior = cf.prior[decider] || cf.prior.sonnet;
    if (category === 'legal_medical' && shortMedical && !stakes) prior = cf.prior.sonnet;
    var ev = (lean ? P.evidence.lean : P.evidence.normal)[category] || {};
    var out = {};
    cf.models.forEach(function (m) {
      var n = 0, p = 0;
      if (m !== 'opus' && ev[m]) { n = ev[m][0]; p = ev[m][1]; }
      var c = (cf.prior_weight * prior[m] + p) / (cf.prior_weight + n);
      if (words > cf.long_words && m !== 'opus') c -= (m === 'haiku' ? cf.long_penalty.haiku : cf.long_penalty.other);
      if (stakes && m !== 'opus') c -= (m === 'haiku' ? cf.stakes_penalty.haiku : cf.stakes_penalty.other);
      out[m] = { conf: pyRound(Math.max(cf.floor, Math.min(cf.ceil, c)), 2), checks: pyRound(n, 1) };
    });
    return out;
  }

  // ---------------------------------------------------------------- turn_cost

  function priceRow(fam, context) {
    var pr = P.prices, key = (fam === 'haiku' && context > pr.haiku_long_at) ? 'haiku_long' : fam;
    var row = {}, base = pr.table[key] || {}, over = pr.overrides[key] || {};
    Object.keys(base).forEach(function (k) { row[k] = base[k]; });
    Object.keys(over).forEach(function (k) { row[k] = over[k]; });
    return row;
  }

  function turnCost(fam, usage, newTokens) {
    var pr = P.prices;
    var context = (usage.context || pr.new_chat_context) + Math.max(0, Math.trunc(newTokens));
    var p = priceRow(fam, context);
    var warm = Math.trunc((usage.warm && usage.warm[fam]) || 0);
    if (!usage.context) warm = Math.max(warm, pr.shared_prefix);
    warm = Math.min(warm, context);
    var first = warm * p.read + (context - warm) * p.write;
    var rest = (pr.steps - 1) * context * p.read;
    return pyRound((first + rest + pr.output * p.out) / 1e6, 5);
  }

  function leanCost(fam, promptTokens) {
    var pr = P.prices, p = priceRow(fam, 0);
    return pyRound(((Math.max(0, Math.trunc(promptTokens)) + pr.lean_system_tokens) * p.in + pr.output * p.out) / 1e6, 6);
  }

  function allCosts(usage, newTokens) {
    var costs = {};
    P.prices.families.forEach(function (f) { costs[f] = turnCost(f, usage, newTokens); });
    ['haiku', 'sonnet'].forEach(function (f) { costs['lean_' + f] = leanCost(f, newTokens); });
    return costs;
  }

  // ---------------------------------------------------------------- route_hook

  function leanOk(category, text, needsCtx, model) {
    return (model === 'haiku' || model === 'sonnet') && !needsCtx && C.leanTypes.has(category) &&
      cpLen(text) < P.route.lean_max_len && !test(C.route.skill_work_re, text);
  }

  function planOptions(category, text, usage, needsCtx, attachments) {
    var rt = P.route, words = wordCount(text);
    var isLean = leanOk(category, text, needsCtx, 'haiku');
    var conf = confidence(category, words, isLean, looksHighStakes(text, attachments),
      category === 'legal_medical' && looksShortMedical(text));
    var costs = allCosts(usage, Math.floor(cpLen(text) / rt.new_tokens_div));
    var options = {};
    ['haiku', 'sonnet', 'opus'].forEach(function (m) {
      var lean = m !== 'opus' && leanOk(category, text, needsCtx, m);
      var cost = costs[lean ? 'lean_' + m : m];
      options[m] = { conf: conf[m].conf, checks: conf[m].checks, effort: effortFor(m, category, text, lean),
        cost: cost === undefined ? null : cost, lean: lean };
    });
    var names = Object.keys(options);
    var sure = names.filter(function (m) { return options[m].conf >= rt.conf_ok; });
    var rec = null;
    if (sure.length) {
      var key = function (m) { return options[m].cost !== null ? options[m].cost : 9e9; };
      rec = sure.reduce(function (a, b) { return key(b) < key(a) ? b : a; });
    } else {
      rec = names.reduce(function (a, b) { return options[b].conf > options[a].conf ? b : a; });
    }
    if (looksSeriousMedical(text)) rec = 'opus';
    return { rec: rec, options: options };
  }

  function decideAskMode(text, first, needsCtx, usage, planRec, options, category) {
    var rt = P.route;
    var last = usage.last_model || null;
    if (looksSeriousMedical(text)) {
      return { model: 'opus', ask: true, why: 'this sounds medically serious, so the strongest model is worth it' };
    }
    if (!first && wordCount(text) <= rt.follow_max_words && test(C.route.follow_re, text) && last) {
      return { model: last, ask: false, why: 'this continues the last answer' };
    }
    if (!first && needsCtx) {
      if (looksStuck(text)) return { model: 'opus', ask: true, why: 'an earlier fix did not work, so the strongest model is worth it' };
      if (looksBig(text, category)) return { model: 'opus', ask: true, why: 'this is a big, many-part request' };
      if (last === 'haiku' && (options.haiku ? options.haiku.conf : 1.0) < rt.conf_ok) {
        return { model: planRec, ask: !!planRec, why: null };
      }
      if (last) return { model: last, ask: false, why: 'this continues the work in this chat' };
      return { model: null, ask: false, why: null };
    }
    return { model: planRec, ask: !!planRec, why: null };
  }

  // ---------------------------------------------------------------- plan

  function emptyResult(extra) {
    var r = { rec: null, ask: false, category: 'chat', why: null, options: {}, planRec: null, needsContext: false,
      stuck: false, big: false, stakes: false, policyVersion: P ? P.version : null };
    if (extra) Object.keys(extra).forEach(function (k) { r[k] = extra[k]; });
    return r;
  }

  var FAMILIES = { haiku: 1, sonnet: 1, opus: 1, fable: 1 };

  function plan(text, ctx) {
    try {
      if (!P) return emptyResult({ error: 'no policy loaded' });
      ctx = ctx || {};
      if (typeof text !== 'string') text = '';
      text = pyStrip(text);
      if (!text) return emptyResult();
      var first = !!ctx.first;
      var chatTokens = Math.max(0, Number(ctx.chatTokens) || 0);
      var last = (typeof ctx.lastModel === 'string' && ctx.lastModel) ? ctx.lastModel : null;
      var usage = { context: Math.trunc(chatTokens), last_model: last, warm: {} };
      if (last && FAMILIES[last] && usage.context) usage.warm[last] = usage.context;
      var category = categorize(text);
      var nc = needsContext(text, first);
      var attachments = Number(ctx.attachments) || 0;
      var po = planOptions(category, text, usage, nc, attachments);
      var d = decideAskMode(text, first, nc, usage, po.rec, po.options, category);
      var why = d.why || P.route.why[category] || P.route.default_why;
      return {
        rec: d.model, ask: d.ask, category: category, why: why, options: po.options, planRec: po.rec,
        needsContext: nc, stuck: looksStuck(text), big: looksBig(text, category), stakes: looksHighStakes(text, attachments),
        policyVersion: P.version
      };
    } catch (e) {
      return emptyResult({ error: String(e && e.message || e) });
    }
  }

  var api = {
    setPolicy: setPolicy,
    plan: plan,
    categorize: function (t) { return P ? categorize(t) : 'chat'; },
    needsContext: function (t, f) { return P ? needsContext(t, !!f) : false; },
    hasPolicy: function () { return !!P; },
    policyVersion: function () { return P ? P.version : null; }
  };
  root.RelayEngine = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (root.RELAY_POLICY) { try { setPolicy(root.RELAY_POLICY); } catch (e) { /* plan() reports no policy */ } }
})(typeof globalThis !== 'undefined' ? globalThis : this);
