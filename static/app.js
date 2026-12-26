'use strict';

const $ = (id) => document.getElementById(id);
const integer = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 0 });
const decimals = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 1 });
const scopes = {
  task: { label: '任务用量', description: '包含主对话 + 子代理 · 自动审批未计入' },
  all: { label: '全部记录', description: '包含主对话 + 子代理 + 自动审批' },
  main: { label: '仅主对话', description: '子代理和自动审批均未计入' },
  agent: { label: '仅子代理', description: '只统计普通子代理 · 按所属主对话归组' },
  review: { label: '仅自动审批', description: '只统计自动审批记录 · 按所属主对话归组' }
};
const providerLabels = { all: '全部代理工具', codex: 'Codex', claude: 'Claude Code', opencode: 'OpenCode', zcode: 'Z Code', gemini: 'Gemini CLI', antigravity: 'Antigravity' };
const originLabels = {
  all: '全部来源', paseo: 'Paseo', orca: 'Orca IDE', cli: 'Codex CLI', desktop: 'Codex 桌面端',
  vscode: 'VS Code', exec: 'codex exec', other: '原生 / 其他', mixed: '多种来源'
};
const originHint = '按本机关联和客户端标识判断来源，包含恢复的历史记录';
const otherHint = '缺少明确的客户端标识，或来自尚未单独列出的工具';
const rangeLabels = { '1': '今天', '3': '最近 3 天', '7': '最近 7 天', '30': '最近 30 天', '90': '最近 90 天', all: '全部时间', custom: '自选日期' };
const categoryLabels = { main: '主对话', agent: '子代理', review: '自动审批', main_tokens: '主对话', agent_tokens: '子代理', review_tokens: '自动审批' };
const n = (value) => Number.isFinite(Number(value)) ? Number(value) : 0;
const exact = (value) => integer.format(n(value));
const decimal = (value) => decimals.format(n(value));
const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const text = (id, value) => { $(id).textContent = value; };
const known = (value) => value !== null && value !== undefined && Number.isFinite(Number(value));
const speed = (value) => known(value) ? Number(value).toFixed(1) : '—';
const average = (item) => item.average_turn_tps ?? item.output_tps;
const samples = (item) => Array.isArray(item.speed_samples) ? item.speed_samples.length : n(item.speed_samples);
const state = { page: 1, jumpToSession: null, allModels: false, data: null, applied: null, preview: false, days: '7', scope: 'task', model: 'all', provider: 'all', origin: 'all', start: '', end: '', search: '', sort: 'tokens', numberFormat: 'compact', chartMetric: 'total', speedMetric: 'average_turn_tps', speedModel: 'follow', factorModel: null, hourMetric: 'total_tokens', modelMetric: 'total', autoRefresh: true, expanded: new Set(), expandedTurns: new Set(), requestId: 0, controller: null, loading: false, draftDates: false };
const live = { data: null, requestId: 0, controller: null, loading: false, error: '', nodes: new Map() };
try {
  const saved = JSON.parse(localStorage.getItem('codex-pulse-preferences-v2') || '{}');
  if (saved.days in rangeLabels) state.days = saved.days;
  if (saved.scope in scopes) state.scope = saved.scope;
  if (saved.provider in providerLabels) state.provider = saved.provider;
  if (Object.hasOwn(originLabels, saved.origin) && saved.origin !== 'mixed') state.origin = saved.origin;
  if (typeof saved.model === 'string') state.model = saved.model;
  if (['tokens', 'output', 'recent', 'speed'].includes(saved.sort)) state.sort = saved.sort;
  if (['compact', 'exact'].includes(saved.numberFormat)) state.numberFormat = saved.numberFormat;
  if (['total', 'net', 'stack', 'output'].includes(saved.chartMetric)) state.chartMetric = saved.chartMetric;
  if (['total', 'output'].includes(saved.modelMetric)) state.modelMetric = saved.modelMetric;
  if (typeof saved.autoRefresh === 'boolean') state.autoRefresh = saved.autoRefresh;
  if (/^\d{4}-\d{2}-\d{2}$/.test(saved.start)) state.start = saved.start;
  if (/^\d{4}-\d{2}-\d{2}$/.test(saved.end)) state.end = saved.end;
} catch { /* Local storage may be disabled; all controls still work. */ }
function savePreferences() {
  const { scope, model, provider, origin, sort, numberFormat, chartMetric, modelMetric, autoRefresh } = state;
  // Do not persist a draft or a date range rejected by the server.
  const { days = '7', start, end } = state.days === 'custom' ? (state.applied || {}) : state;
  try { localStorage.setItem('codex-pulse-preferences-v2', JSON.stringify({ days, scope, model, provider, origin, start, end, sort, numberFormat, chartMetric, modelMetric, autoRefresh })); } catch { /* Optional preference storage. */ }
}
function compact(value) {
  const number = n(value);
  if (number >= 100000000) return `${(number / 100000000).toFixed(2).replace(/\.?0+$/, '')} 亿`;
  if (number >= 10000) return `${(number / 10000).toFixed(number >= 1000000 ? 1 : 2).replace(/\.?0+$/, '')} 万`;
  return exact(number);
}
function amount(value) { return state.numberFormat === 'exact' ? exact(value) : compact(value); }
function percent(value) { return `${Math.max(0, Math.min(100, n(value) * 100)).toFixed(1)}%`; }
function dateTime(value, showSeconds = false) {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  try { return new Intl.DateTimeFormat('zh-CN', { timeZone: state.data?.timezone || undefined, year: showSeconds ? 'numeric' : undefined, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: showSeconds ? '2-digit' : undefined, hour12: false }).format(date); }
  catch { return date.toLocaleString('zh-CN'); }
}
function duration(seconds) {
  if (!known(seconds) || Number(seconds) <= 0) return '—';
  const tenths = Math.round(seconds * 10);
  if (tenths < 600) return tenths ? `${decimal(tenths / 10)} 秒` : '小于 0.1 秒';
  const whole = Math.round(seconds);
  if (whole < 3600) return `${Math.floor(whole / 60)} 分 ${whole % 60} 秒`;
  return `${Math.floor(whole / 3600)} 小时 ${Math.floor(whole % 3600 / 60)} 分`;
}
function ttft(value) { return known(value) ? `${decimal(Number(value) / 1000)} 秒` : '无记录'; }
function setMetric(id, value, raw) {
  text(id, value);
  $(id).title = raw === undefined ? '' : `${exact(raw)} tokens`;
}
function selection() { return { days: state.days, scope: state.scope, model: state.model, provider: state.provider, origin: state.origin, ...(state.days === 'custom' ? { start: state.start, end: state.end } : {}) }; }
function queryParams(filters) { return new URLSearchParams(Object.entries(filters).filter(([, value]) => value !== undefined && value !== null)); }
function sourceFilterLabel(filters = {}) { return `${providerLabels[filters.provider || 'all'] || '未知代理工具'} · ${originLabels[filters.origin || 'all'] || '未知会话来源'}`; }
function sourceBadges(row) {
  const provider = providerLabels[row.provider || 'codex'] || '未知代理工具';
  const origin = originLabels[row.origin] || originLabels.other;
  const hint = row.origin === 'mixed' ? row.origins.map(key => originLabels[key]).join('、')
    : origin === originLabels.other ? otherHint : originHint;
  return `<span class="provider-badge">${esc(provider)}</span><span class="origin-badge${origin !== originLabels.other ? ' linked' : ''}" title="${esc(hint)}">${esc(origin)}</span>`;
}
function reasoningText(row) {
  const coverage = row.reasoning_coverage || (!row.provider || row.provider === 'codex' ? 'full' : 'none');
  if (coverage === 'none') return '未单列（不等于 0）';
  if (coverage === 'partial') return `已记录部分：${exact(row.reasoning_output_tokens)} tokens${known(row.reasoning_unknown_requests) ? `（${exact(row.reasoning_unknown_requests)} 条未单列）` : ''}`;
  return known(row.reasoning_output_tokens) ? `${exact(row.reasoning_output_tokens)} tokens` : '未单列（不等于 0）';
}
function filtersLabel(filters = {}, range) {
  const dateLabel = range?.start && range?.end ? `${range.start} 至 ${range.end}` : rangeLabels[filters.days] || '所选范围';
  return `${dateLabel} · ${scopes[filters.scope]?.label || '任务用量'} · ${filters.model === 'all' ? '全部模型' : filters.model || '全部模型'} · ${sourceFilterLabel(filters)}`;
}
function renderContext(data) {
  const filters = state.applied;
  const preview = state.preview ? `缓存预览（可能已过期，生成于 ${dateTime(data.generated_at, true)}） · ` : '';
  text('active-filters', preview + filtersLabel(filters, data.range));
  text('scope-description', `${scopes[filters.scope]?.description || '按当前统计对象筛选'} · ${originHint}`);
  text('sessions-scope-note', `${scopes[filters.scope]?.description || ''}。点击任意一行查看详情。`);
  const trendModels = data.filters?.available_models || (data.models || []).map((m) => m.model);
  const available = [...trendModels];
  const mismatch = state.model !== 'all' && !available.includes(state.model);
  $('context').classList.toggle('notice', state.preview || mismatch);
  $('model-select').title = filters.model === 'all' ? '全部模型' : filters.model;
  const otherFilters = ['origin', 'provider', 'scope'].filter(key => filters[key] !== (key === 'scope' ? 'task' : 'all')).length;
  $('more-filters').querySelector('span').textContent = otherFilters ? '筛选 · '+otherFilters : '筛选';
  $('mobile-filters').hidden = !otherFilters;
  text('mobile-filters', [scopes[filters.scope].label, providerLabels[filters.provider], originLabels[filters.origin]].join(' · '));
  $('scope-select').title = scopes[filters.scope].description;
  $('help').classList.toggle('has-warnings', Boolean(data.source?.warnings?.length));
  for (const key of ['model','provider','origin','scope']) {
    $(key+'-select').closest('label').classList.toggle('selected', filters[key] !== (key === 'scope' ? 'task' : 'all'));
  }
  if (mismatch) {
    available.push(state.model);
    text('scope-description', '当前统计对象、代理工具和来源下没有这个模型的用量记录，请切换到「全部模型」或调整筛选。');
  }
  $('model-select').innerHTML = '<option value="all">全部模型</option>' + available.map((model) => `<option value="${esc(model)}">${esc(model)}</option>`).join('');
  $('model-select').value = state.model;
  const selectedModel = state.speedModel.startsWith('model:') ? state.speedModel.slice(6) : null;
  const reset = selectedModel && !trendModels.includes(selectedModel);
  if (reset) state.speedModel = 'follow';
  $('speed-model-select').innerHTML = '<option value="follow">跟随全局模型</option><option value="all">全部模型</option>' + trendModels.map((model) => `<option value="${esc('model:' + model)}">${esc(model)}</option>`).join('');
  $('speed-model-select').value = state.speedModel;
  if (reset) state.speedModelReset = true;
  updateExport();
}
function updateExport() {
  const link = $('export-button');
  if (!state.data || state.preview) {
    link.removeAttribute('href');
    link.setAttribute('aria-disabled', 'true');
    link.title = state.preview ? '统计更新后可导出 CSV' : '';
    return;
  }
  const params = queryParams(state.applied);
  params.set('type', $('export-type').value);
  link.href = `/api/export.csv?${params}`;
  link.setAttribute('aria-disabled', 'false');
  link.title = `导出当前已展示的数据：${filtersLabel(state.applied, state.data.range)}`;
}
function renderSummary(data) {
  const s = data.summary || {};
  $('metrics').classList.toggle('precise', state.numberFormat === 'exact');
  setMetric('today-value', amount(s.today_all_tokens), s.today_all_tokens);
  setMetric('filtered-value', amount(s.today_tokens), s.today_tokens);
  setMetric('total-value', amount(s.total_tokens), s.total_tokens);
  setMetric('output-total-value', amount(s.output_tokens), s.output_tokens);
  setMetric('sessions-value', exact(s.session_count));
  const f = state.applied;
  const label = f.model !== 'all' ? f.model : f.provider !== 'all' ? providerLabels[f.provider]
    : f.origin !== 'all' ? originLabels[f.origin] : scopes[f.scope].label;
  text('filtered-tag', f.model === 'all' ? '跟随筛选 · ' + label : label);
  $('filtered-tag').title = filtersLabel({...f, days:'1'});
  const period = f.days !== 'custom' ? rangeLabels[f.days]
    : data.range.start === data.range.end ? data.range.start : data.range.start + ' 至 ' + data.range.end;
  text('total-tag', period);
  text('output-total-tag', period);
  text('zone', data.timezone);
  text('today-description', `本机今日总量按 ${data.timezone} 汇总所有记录，包含自动审批。默认的任务用量包含主对话和子代理，排除自动审批。今日筛选用量随模型、代理工具、会话来源和统计对象变化。这两项都以今天为准。范围卡、趋势图和排行同时遵循日期和其他筛选。用量卡中的缓存占比按总量计算，扣除缓存后为非缓存输入与输出之和。`);
  $('today-filter').hidden = s.today_tokens > 0 || !s.today_all_tokens;
  const latest = data.source?.coverage?.latest_date;
  text('today-match', `今天没有符合筛选的记录${latest ? ' · 最近匹配于 '+latest : ''}。本机今日总量仍包含其他记录。`);
  for (const [key, total, cached] of [['today', s.today_all_tokens, s.today_all_cached_input_tokens],
      ['filtered', s.today_tokens, s.today_cached_input_tokens], ['total', s.total_tokens, s.cached_input_tokens]]) {
    const net = n(total) - n(cached);
    const share = total ? ` · ${percent(cached / total)}` : '';
    setMetric(`${key}-net`, known(cached) ? amount(net) : '—', known(cached) ? net : undefined);
    setMetric(`${key}-cache`, known(cached) ? amount(cached) + share : '—', known(cached) ? cached : undefined);
  }
  const hasReasoning = n(s.reasoning_known_requests) > 0;
  setMetric('output-reasoning', hasReasoning ? amount(s.reasoning_output_tokens) : '未单列', hasReasoning ? s.reasoning_output_tokens : undefined);
  text('output-coverage', `${exact(s.reasoning_known_requests)} / ${exact(s.request_count)}`);
  text('thread-count', exact(s.thread_count));
  text('request-count', exact(s.request_count));
  text('composition-total', amount(s.total_tokens));
  $('composition-total').title = `${exact(s.total_tokens)} tokens`;
  const values = [s.uncached_input_tokens ?? Math.max(0, n(s.input_tokens) - n(s.cached_input_tokens)), s.cached_input_tokens, s.output_tokens];
  ['uncached-value', 'cached-value', 'output-value'].forEach((id, i) => setMetric(id, amount(values[i]), values[i]));
  text('cache-rate', s.input_tokens ? percent(n(s.cache_hit_rate) / 100) : '—');
  const total = values.reduce((sum, item) => sum + n(item), 0);
  const ring = $('composition-bar');
  ring.style.setProperty('--a', (total ? values[0]/total*100 : 0)+'%');
  ring.style.setProperty('--b', (total ? (values[0]+values[1])/total*100 : 0)+'%');
  ring.classList.toggle('empty', !total);
  $('composition-bar').setAttribute('aria-label', `非缓存输入 ${exact(values[0])}，缓存输入 ${exact(values[1])}，输出 ${exact(values[2])} tokens`);
  $('metrics').setAttribute('aria-busy', 'false');
  text('average-speed', speed(average(s)));
  text('combined-speed', speed(s.combined_tps));
  text('average-formula', known(average(s)) ? `${exact(s.speed_output_tokens)} tokens ÷ ${decimal(s.active_seconds)} 秒 = ${speed(average(s))} tok/s` : '暂无可计算的完成样本');
  text('combined-formula', known(s.combined_tps) ? `${exact(s.speed_output_tokens)} tokens ÷ ${decimal(s.active_wall_seconds)} 秒 = ${speed(s.combined_tps)} tok/s` : '暂无可计算的完成样本');
  text('speed-samples', `${exact(samples(s))} 轮`);
  text('speed-excluded', `${exact(s.excluded_turn_count)} 轮`);
  text('parallelism-value', known(s.parallelism) ? `${Number(s.parallelism).toFixed(2)}×` : '—');
  text('ttft-value', ttft(s.ttft_median_ms));
  const notes = [`速度样本输出 ${exact(s.speed_output_tokens)} tokens；用量总览可能包含尚无完整时间记录的输出。`];
  if (n(s.mixed_model_excluded_turn_count)) notes.push(`另有 ${exact(s.mixed_model_excluded_turn_count)} 个混合模型轮次无法拆分耗时，未参与当前模型速度。`);
  if (n(s.outside_range_turn_count)) notes.push(`另有 ${exact(s.outside_range_turn_count)} 轮的完成日期在所选范围外。`);
  notes.push('缺少完整时间可能来自未完成轮次、日志缺失或当前代理存储格式不支持。首 token 等待仅基于有记录的完成样本。');
  text('speed-coverage', notes.join(''));
}
function niceMax(value) {
  if (value <= 0) return 100;
  const magnitude = Math.pow(10, Math.floor(Math.log10(value)));
  const normalized = value / magnitude;
  return (normalized <= 1 ? 1 : normalized <= 2 ? 2 : normalized <= 4 ? 4 : normalized <= 5 ? 5 : normalized <= 8 ? 8 : 10) * magnitude;
}
function renderChart(data) {
  const daily = data.daily || [];
  const single = daily.length === 1;
  const rows = single ? data.hourly : daily;
  const mode = state.chartMetric;
  const stack = mode === 'stack';
  const caption = {total:'总用量', net:'扣除缓存读取', output:'输出', stack:'用量构成'}[mode];
  $('usage-details').classList.toggle('single', single);
  text('trend-heading', single ? '当日用量趋势' : '每日用量趋势');
  text('trend-range', single ? daily[0].date + ' · 按小时' : data.range.start + ' — ' + data.range.end);
  document.querySelectorAll('[data-chart-metric]').forEach((button) => {
    const active = button.dataset.chartMetric === mode;
    button.classList.toggle('selected', active);
    button.setAttribute('aria-pressed', String(active));
  });
  const container = $('daily-chart');
  $('chart-tip').hidden = true;
  const colors = ['uncached','cached','output'];
  const names = ['非缓存输入','缓存读取','输出'];
  $('chart-legend').innerHTML = stack ? names.map((name,i) => `<span><i class="legend-dot ${colors[i]}"></i>${name}</span>`).join('')
    : `<span><i class="legend-dot ${mode === 'output' ? 'output' : 'uncached'}"></i>${caption} · tokens</span>`;
  const values = rows.map(row => mode === 'net' ? row.total_tokens - row.cached_input_tokens : mode === 'output' ? row.output_tokens : row.total_tokens);
  const high = Math.max(0,...values);
  if (!high) {
    container.innerHTML = '<div class="chart-placeholder">所选范围没有可显示的' + caption + '记录</div>';
    text('trend-summary', '');
    return;
  }
  const width = Math.max(260, container.clientWidth);
  const height = 236, left = width < 420 ? 58 : 68, right = width - 22, top = 15, base = height - 31;
  const max = niceMax(high);
  const color = mode === 'output' ? 'var(--orange)' : 'var(--accent)';
  const x = i => left + (right-left) * (stack ? (i+.5)/rows.length : i/(rows.length-1));
  const y = v => base - v/max * (base-top);
  const formatLabel = r => single ? r.hour + '时' : r.date.slice(5).replace('-', '/');
  text('trend-summary', `峰值  ${formatLabel(rows[values.indexOf(high)])} · ${amount(high)}`);
  let svg = `<svg viewBox="0 0 ${width} ${height}" role="group" aria-label="${caption}趋势" style="color:${color}">
    <defs><linearGradient id="area-fill" x1="0" x2="0" y1="0" y2="1"><stop stop-color="currentColor" stop-opacity=".23"/><stop offset="1" stop-color="currentColor" stop-opacity=".015"/></linearGradient></defs>`;
  for (let i=0; i<=4; i++) {
    const v = max * i / 4;
    svg += `<line class="chart-gridline" x1="${left}" y1="${y(v)}" x2="${right}" y2="${y(v)}"/><text class="axis-text" text-anchor="end" x="${left-10}" y="${y(v)+4}">${compact(v)}</text>`;
  }
  if (!stack) {
    let path = `M${x(0)} ${y(values[0])}`;
    // Keep each curve inside the two observed endpoints.
    values.slice(1).forEach((v,i) => {
      const mid = (x(i)+x(i+1))/2;
      path += rows.length > 31 ? `L${x(i+1)} ${y(v)}` : `C${mid} ${y(values[i])} ${mid} ${y(v)} ${x(i+1)} ${y(v)}`;
    });
    svg += `<path d="${path} L${right} ${base} H${left} Z" fill="url(#area-fill)"/><path d="${path}" stroke="currentColor" stroke-width="2.6" stroke-linejoin="round" fill="none"/>`;
  }
  const step = Math.max(1,Math.ceil((rows.length-1)/Math.max(1, Math.floor((right-left)/(single ? 44 : 59)))));
  const slot = x(1)-x(0);
  rows.forEach((row,i) => {
    const cx = x(i), cy = y(values[i]);
    const breakdown = [row.input_tokens-row.cached_input_tokens, row.cached_input_tokens, row.output_tokens];
    const info = [single ? row.hour+' 时' : row.date, '总用量 '+exact(row.total_tokens), ...names.map((label,j)=>label+' '+exact(breakdown[j])), '扣除缓存 '+exact(row.total_tokens-row.cached_input_tokens)];
    if (i === rows.length-1 || (i % step === 0 && rows.length-1-i >= step*.7)) {
      svg += `<text class="axis-text" x="${cx}" y="${height-6}" text-anchor="middle">${esc(formatLabel(row))}</text>`;
    }
    if (stack) {
      let sum = 0;
      breakdown.forEach((value,j)=>{
        sum += value;
        const w = Math.min(38,slot*.6);
        svg += `<rect class="${colors[j]}" x="${cx-w/2}" y="${y(sum)}" width="${w}" height="${value/max*(base-top)}" rx="1"/>`;
      });
    }
    svg += `<g class="data-point" role="img" tabindex="0" aria-label="${esc(info.join('，'))}" data-tip="${esc(info.join('\n'))}">
      <path class="cross" d="M${cx} ${top} V${base}" stroke="currentColor" stroke-dasharray="3 4"/>
      ${stack ? '' : `<circle class="dot${rows.length>15?' dense':''}" cx="${cx}" cy="${cy}" r="4" stroke-width="2.4" stroke="currentColor"/>`}
      <rect x="${cx-slot/2}" y="0" width="${slot}" height="${base+5}" fill="transparent"/></g>`;
  });
  container.innerHTML = svg+'</svg>';
}

function showPoint(event) {
  const target = event.target.closest('[data-tip]');
  const tip = $('chart-tip');
  if (!target) { tip.hidden = true; return; }
  const rect = target.getBoundingClientRect();
  tip.textContent = target.dataset.tip;
  tip.hidden = false;
  const x = rect.x + rect.width/2;
  tip.style.left = Math.max(6, x+tip.offsetWidth+20 < window.innerWidth ? x+12 : x-12-tip.offsetWidth)+'px';
  tip.style.top = Math.max(6, Math.min(rect.top+4,window.innerHeight-tip.offsetHeight-8))+'px';
}
for (const name of ['pointerover','focusin','click']) $('daily-chart').addEventListener(name,showPoint);
for (const name of ['pointerleave','focusout']) $('daily-chart').addEventListener(name,() => { $('chart-tip').hidden=true; });
window.addEventListener('scroll', () => { $('chart-tip').hidden=true; },{passive:true});
document.addEventListener('keydown', event => { if (event.key==='Escape') $('chart-tip').hidden=true; });

function renderSpeedTrend(data) {
  const field = state.speedMetric;
  const modelLabel = state.speedModel === 'follow' ? `跟随全局模型（${state.applied.model === 'all' ? '全部模型' : state.applied.model}）` : state.speedModel === 'all' ? '全部模型' : state.speedModel.slice(6);
  const series = state.speedModel === 'all' ? data.speed_trends.all : state.speedModel.startsWith('model:') ? (data.speed_trends.models[state.speedModel.slice(6)] || []) : data.daily;
  const byDate = new Map(series.map((day) => [day.date, day]));
  const days = (data.daily || []).map((day) => byDate.get(day.date) || {date: day.date});
  text('speed-model-context', `${state.speedModelReset ? '原趋势模型不在当前范围内，已回到跟随全局模型。 ' : ''}${modelLabel} · ${data.range.start} 至 ${data.range.end}${state.speedModel.startsWith('model:') ? ' · 仅完整单模型轮次' : ''}`);
  const label = field === 'combined_tps' ? '合计吞吐' : '平均轮次速度';
  document.querySelectorAll('[data-speed-metric]').forEach((button) => { const active = button.dataset.speedMetric === field; button.classList.toggle('selected', active); button.setAttribute('aria-pressed', String(active)); });
  if (!days.some((day) => known(day[field]))) {
    $('speed-trend-chart').innerHTML = '<div class="chart-placeholder"><span>这段时间没有速度样本</span><small>速度只统计具有完整起止时间的已完成轮次。</small></div>';
    return;
  }
  const width = Math.max(260, $('speed-trend-chart').clientWidth);
  const height = 225, left = 60, right = 20, top = 15, bottom = 30;
  const plotWidth = width - left - right, plotHeight = height - top - bottom;
  const max = niceMax(Math.max(...days.filter((day) => known(day[field])).map((day) => Number(day[field]))));
  const slotWidth = plotWidth / days.length;
  const labelStep = Math.max(1, Math.ceil(days.length / Math.max(2, Math.floor(plotWidth / 65))));
  let markup = `<svg viewBox="0 0 ${width} ${height}" role="img" aria-labelledby="speed-chart-title speed-chart-description"><title id="speed-chart-title">每日${label}</title><desc id="speed-chart-description">按完成日期统计，单位 tok/s；没有速度样本的日期显示为空缺。包含思考、工具执行与等待。</desc>`;
  for (let i = 0; i <= 4; i++) {
    const y = top + plotHeight * (1 - i / 4);
    markup += `<line class="chart-gridline" x1="${left}" y1="${y}" x2="${width - right}" y2="${y}"/><text class="axis-text" x="${left - 9}" y="${y + 3}" text-anchor="end">${esc(decimal(max * i / 4))}</text>`;
  }
  let previous = null, points = '';
  days.forEach((day, i) => {
    const x = left + (i + .5) * slotWidth;
    if (known(day[field])) {
      const y = top + plotHeight * (1 - Number(day[field]) / max);
      if (previous) markup += `<line class="speed-trend-line" x1="${previous.x}" y1="${previous.y}" x2="${x}" y2="${y}"/>`;
      const description = `${modelLabel} · ${day.date}：${label} ${speed(day[field])} tok/s；${amount(samples(day))} 个速度样本`;
      points += `<circle class="speed-trend-point" cx="${x}" cy="${y}" r="4" tabindex="0" role="img" aria-label="${esc(description)}"><title>${esc(description)}</title></circle>`;
      previous = { x, y };
    } else previous = null;
    if ((i % labelStep === 0 && days.length - 1 - i >= Math.max(1, labelStep * .55)) || i === days.length - 1) markup += `<text class="axis-text" x="${x}" y="${height - 8}" text-anchor="middle">${esc(String(day.date || '').slice(5).replace('-', '/'))}</text>`;
  });
  $('speed-trend-chart').innerHTML = markup + points + '</svg>';
}
function factorKey(group) { return JSON.stringify([group.provider, group.model]); }
function renderSpeedFactors(data) {
  const factors = data.speed_factors;
  const groups = factors.groups;
  const previous = state.factorModel;
  const group = groups.find((item) => factorKey(item) === previous) || groups[0];
  state.factorModel = group ? factorKey(group) : null;
  const select = $('factor-model-select');
  select.disabled = !group;
  select.innerHTML = group ? groups.map((item) => `<option value="${esc(factorKey(item))}">${esc(providerLabels[item.provider] || item.provider)} · ${esc(item.model)}（${amount(item.samples)} 轮）</option>`).join('') : '<option>暂无可比较模型</option>';
  if (group) select.value = state.factorModel;
  const reset = previous && previous !== state.factorModel;
  text('factor-selection', `${reset ? '原对比模型不在当前筛选范围，已重新选择。 ' : ''}${group ? `当前模型 ${providerLabels[group.provider] || group.provider} · ${group.model}，${amount(group.samples)} 个完成轮次。` : '当前筛选范围没有可比较的单模型完成轮次。'}`);
  text('factor-coverage', `目标样本 ${amount(factors.eligible_samples)} 轮；排除混合模型 ${amount(factors.excluded_mixed_model_samples)} 轮、未知模型 ${amount(factors.excluded_unknown_model_samples)} 轮。请求输入峰值未知 ${amount(factors.context_unknown_samples)} 轮；${group ? `当前模型已知 ${amount(group.context_known_samples)} / ${amount(group.samples)} 轮。` : ''}并发参考池包含本机所有可靠的已完成区间，不受全局筛选限制，共 ${amount(factors.concurrency_pool_samples)} 轮。`);
  if (!group) {
    $('factor-charts').innerHTML = '<p class="factor-empty">没有可展示的样本。</p>';
    text('factor-observation', '样本不足，暂不能比较速度。');
    return;
  }
  const charts = [
    { rows: group.concurrency, title: '观测并发', detail: '轮次内同时进行的已完成轮次数（包含自身），按时间加权平均；并非应用窗口、配置或模型请求并发。实时及缺失区间未计入，覆盖可能偏低。' },
    { rows: group.context, title: '请求输入峰值（上下文规模近似）', detail: '单次请求输入峰值含缓存；不是整轮累计输入或真实上下文窗口占比。未知值不分档；k = 1,000 tokens。' }
  ];
  $('factor-charts').innerHTML = charts.map(({ rows, title, detail }) => {
    const maximum = Math.max(0, ...rows.map((row) => known(row.median_tps) ? Number(row.median_tps) : 0));
    const items = rows.map((row, index) => {
      const value = known(row.median_tps) ? `${speed(row.median_tps)} tok/s` : '暂无速度';
      const delta = index === 0 ? (row.samples >= factors.min_comparison_samples && Number(row.median_tps) > 0 ? '基准' : '基准样本不足或速度为 0') : known(row.baseline_delta_pct) ? `相对首档 ${Number(row.baseline_delta_pct) > 0 ? '+' : ''}${decimal(row.baseline_delta_pct)}%` : '相对首档：样本不足或基准不可用';
      const width = maximum && known(row.median_tps) ? Math.max(0, Number(row.median_tps)) / maximum * 100 : 0;
      return `<div class="factor-row"><div class="factor-row-heading"><strong>${esc(row.label)}</strong><span>${value} · ${amount(row.samples)} 轮</span></div><div class="factor-bar" aria-hidden="true"><span style="width:${width}%"></span></div><div class="factor-row-detail"><span>${delta}</span><span>首 token 等待：${ttft(row.ttft_median_ms)}（${amount(row.ttft_samples)} 轮）</span></div></div>`;
    }).join('');
    return `<article class="factor-chart"><h3>${title}</h3><p>${detail}</p>${items}</article>`;
  }).join('');
  const observations = charts.flatMap(({ rows, title }) => {
    const row = rows.slice(1).filter((item) => known(item.baseline_delta_pct)).at(-1);
    return row ? [`${title}「${row.label}」的速度中位数相对首档 ${Number(row.baseline_delta_pct) > 0 ? '+' : ''}${decimal(row.baseline_delta_pct)}%`] : [];
  });
  text('factor-observation', observations.length ? `${observations.join('；')}。` : '当前无法与首档比较：样本不足或首档速度不可用，请结合各档样本数查看。');
}
function renderHourly(data) {
  const rows = data.hourly || [], field = state.hourMetric;
  const label = field === 'output_tokens' ? '输出' : '总用量';
  text('hourly-timezone', `当地小时 · ${data.timezone || '本地时区'}`);
  document.querySelectorAll('[data-hour-metric]').forEach((button) => { const active = button.dataset.hourMetric === field; button.classList.toggle('selected', active); button.setAttribute('aria-pressed', String(active)); });
  if (!rows.some((row) => n(row[field]) > 0)) {
    $('hourly-chart').innerHTML = `<div class="chart-placeholder"><span>所选日期内没有${label}记录</span><small>可调整日期或其他筛选。</small></div>`;
    return;
  }
  const width = Math.max(260, $('hourly-chart').clientWidth);
  const height = 225, left = 60, right = 20, top = 15, bottom = 30;
  const plotWidth = width - left - right, plotHeight = height - top - bottom;
  const max = niceMax(Math.max(...rows.map((row) => n(row[field]))));
  const slotWidth = plotWidth / 24, barWidth = Math.min(26, slotWidth * .65);
  let markup = `<svg viewBox="0 0 ${width} ${height}" role="img" aria-labelledby="hour-chart-title hour-chart-description"><title id="hour-chart-title">小时${label}分布</title><desc id="hour-chart-description">所选日期内按当地小时累计，非每小时平均或实时速率。</desc>`;
  for (let i = 0; i <= 4; i++) {
    const y = top + plotHeight * (1 - i / 4);
    markup += `<line class="chart-gridline" x1="${left}" y1="${y}" x2="${width - right}" y2="${y}"/><text class="axis-text" x="${left - 9}" y="${y + 3}" text-anchor="end">${esc(compact(max * i / 4))}</text>`;
  }
  rows.forEach((row) => {
    const x = left + row.hour * slotWidth + (slotWidth - barWidth) / 2;
    const barHeight = n(row[field]) / max * plotHeight;
    const description = `${row.hour} 时：总用量 ${exact(row.total_tokens)}，输出 ${exact(row.output_tokens)} tokens，${exact(row.request_count)} 条用量记录`;
    markup += `<g class="bar-group" tabindex="0" role="img" aria-label="${esc(description)}"><title>${esc(description)}</title><rect x="${x}" y="${top + plotHeight - barHeight}" width="${barWidth}" height="${barHeight}" fill="${field === 'output_tokens' ? 'var(--orange)' : 'var(--accent)'}" rx="2"/></g>`;
    if (row.hour % (width < 470 ? 3 : width < 640 ? 2 : 1) === 0) markup += `<text class="axis-text" x="${x + barWidth / 2}" y="${height - 8}" text-anchor="middle">${row.hour}</text>`;
  });
  $('hourly-chart').innerHTML = markup + '</svg>';
}
function renderWeek(data) {
  const week = data.week_over_week;
  if (!week) { $('week-comparison').textContent = '暂无周环比数据'; return; }
  const current = week.current, previous = week.previous;
  const range = (period) => `<span title="${esc(period.start_at)} — ${esc(period.end_at)}">${esc(period.start_at.slice(0, 16).replace('T', ' '))} — ${esc(period.end_at.slice(0, 16).replace('T', ' '))}</span>`;
  const change = (field) => {
    if (field === 'average_turn_tps' && (!current.speed_samples || !previous.speed_samples)) return '样本不足';
    if (!known(week.change_pct[field])) return '无可计算基线';
    const value = Number(week.change_pct[field]);
    return `${value > 0 ? '+' : ''}${decimal(value)}%`;
  };
  const metrics = [['total_tokens', '总用量'], ['output_tokens', '输出用量'], ['average_turn_tps', '平均轮次速度']];
  let markup = `<div class="week-ranges"><span>本周：${range(current)}</span><span>上周：${range(previous)}</span><span>时区：${esc(data.timezone || '本地时区')}</span></div>`;
  if (!previous.request_count && !previous.speed_samples) markup += '<p class="week-empty">上周同期未观测到记录</p>';
  markup += '<div class="week-metrics">';
  metrics.forEach(([field, label]) => {
    const isSpeed = field === 'average_turn_tps';
    const value = (period) => isSpeed ? `${speed(period[field])} tok/s（${amount(period.speed_samples)} 个样本）` : `${amount(period[field])} tokens`;
    markup += `<div><strong>${label}</strong><span>本周 ${esc(value(current))}</span><span>上周 ${esc(value(previous))}</span><span>较上期 ${esc(change(field))}</span></div>`;
  });
  $('week-comparison').innerHTML = markup + '</div>';
}
function renderModels(data) {
  const field = state.modelMetric === 'output' ? 'output_tokens' : 'total_tokens';
  const selected = state.applied.model !== 'all';
  const rows = [...(selected ? data.sessions : data.models)].sort((a,b) => b[field] - a[field]);
  const total = data.summary[field];
  const limit = !selected && state.allModels ? rows.length : 5;
  text('models-heading', selected ? '主对话用量排行' : '模型用量排行');
  $('more-models').hidden = !selected && rows.length <= 5;
  text('more-models', selected ? '清除模型筛选' : state.allModels ? '收起' : '全部 '+rows.length+' 个模型 →');
  const note = rows.length > 5 ? '前 5 名 · 点击查看详情' : '点击查看对话详情';
  text('rank-note', !rows.length ? '' : selected ? note : '点击模型筛选');
  $('models-list').innerHTML = rows.slice(0,limit).map(row => {
    const share = total ? row[field]/total : 0;
    const name = selected ? row.title || '未命名对话' : row.model;
    const target = selected ? 'data-ranked-session' : 'data-model';
    const label = (selected ? '查看 ' : '筛选 ') + name;
    return `<button type="button" class="model-item" ${target}="${esc(selected ? row.id : row.model)}" title="${esc(label)} · ${exact(row[field])} tokens">
      <span class="model-item-header"><span class="model-name">${esc(name)}</span><b>${amount(row[field])}</b><span class="model-share">${total ? percent(share) : '—'}</span></span>
      <span class="model-bar"><span style="width:${share*100}%"></span></span></button>`;
  }).join('') || '<div class="chart-placeholder">当前筛选下没有用量记录</div>';
}
function selectModel(model) {
  $('model-select').value = model;
  $('model-select').dispatchEvent(new Event('change'));
}
$('models-list').addEventListener('click', event => {
  const row = event.target.closest('button');
  if (!row) return;
  if (row.dataset.model) { selectModel(row.dataset.model); return; }
  state.search = $('search-input').value = '';
  state.jumpToSession = row.dataset.rankedSession;
  state.expanded.add(state.jumpToSession);
  location.hash = 'conversations';
});
$('more-models').addEventListener('click', () => {
  if (state.applied.model !== 'all') { selectModel('all'); return; }
  state.allModels = !state.allModels;
  renderModels(state.data);
});

function detailRow(session, detailId) {
  const turns = Array.isArray(session.turns) ? session.turns : [];
  const models = session.models?.length ? session.models.join('、') : session.model || '未知';
  const turnRows = turns.map((turn) => `<tr><td>${esc(dateTime(turn.completed_at))}</td><td>${esc(categoryLabels[turn.category] || '未知')}<span class="turn-source-badges">${sourceBadges(turn)}</span></td><td>${esc(turn.model || '未知')}</td><td>${exact(turn.output_tokens)}</td><td>${duration(turn.duration_seconds)}</td><td>${speed(turn.output_tps)} tok/s</td><td>${ttft(turn.ttft_ms)}</td></tr>`).join('');
  const notes = [`基于 ${exact(samples(session))} 个完整轮次、${exact(session.speed_output_tokens)} 个输出 tokens；${exact(session.excluded_turn_count)} 轮缺少完整时间。`];
  if (n(session.mixed_model_excluded_turn_count)) notes.push(`${exact(session.mixed_model_excluded_turn_count)} 个混合模型轮次无法拆分耗时。`);
  if (n(session.outside_range_turn_count)) notes.push(`${exact(session.outside_range_turn_count)} 轮的完成日期在范围外。`);
  return `<tr class="session-detail" id="${detailId}"><td colspan="6"><p class="detail-heading">当前筛选下的对话统计 <span class="detail-source-badges">${sourceBadges(session)}</span></p><dl class="detail-grid"><div><dt>平均轮次速度</dt><dd>${speed(average(session))} tok/s<small>输出 ÷ 累计耗时</small></dd></div><div><dt>活跃期间合计吞吐</dt><dd>${speed(session.combined_tps)} tok/s<small>同一批输出 ÷ 区间并集</small></dd></div><div><dt>累计轮次耗时</dt><dd>${duration(session.active_seconds)}<small>${decimal(session.active_seconds)} 秒</small></dd></div><div><dt>活跃时长 · 重叠只计一次</dt><dd>${duration(session.active_wall_seconds)}<small>${decimal(session.active_wall_seconds)} 秒</small></dd></div><div><dt>平均并行系数</dt><dd>${known(session.parallelism) ? `${Number(session.parallelism).toFixed(2)}×` : '—'}</dd></div><div><dt>首 token 等待中位数</dt><dd>${ttft(session.ttft_median_ms)}</dd></div><div><dt>推理输出 · 已含在输出</dt><dd>${esc(reasoningText(session))}</dd></div><div><dt>模型</dt><dd>${esc(models)}</dd></div></dl><p class="detail-note">${esc(notes.join(''))}速度包含思考、工具与等待，按完成日期筛选。</p><div class="source-breakdown"><span>主对话<strong>${exact(session.main_tokens ?? session.total_tokens)}</strong></span><span>子代理<strong>${exact(session.agent_tokens)}</strong></span><span>自动审批<strong>${exact(session.review_tokens)}</strong></span><span>单位：tokens · 仅当前筛选计入部分</span></div><details class="details-box" data-turn-details="${esc(session.id)}"${state.expandedTurns.has(session.id) ? ' open' : ''}><summary>最近已完成轮次 · ${exact(session.turns_total ?? turns.length)} 轮${n(session.turns_total) > turns.length ? `，展示最近 ${exact(turns.length)} 轮` : ''}</summary>${turns.length ? `<div class="turn-scroll"><table class="turn-table"><thead><tr><th>完成时间</th><th>来源</th><th>模型</th><th>输出 tokens</th><th>轮次耗时</th><th>平均有效速度</th><th>首 token 等待</th></tr></thead><tbody>${turnRows}</tbody></table></div><p class="turn-note">此处只展示参与速度计算的轮次；导出「已完成轮次」可获取当前范围完整样本。</p>` : '<p class="turn-note">当前筛选下没有具备完整时间的已完成轮次。</p>'}</details><details class="details-box"><summary>记录标识与时间</summary><p class="detail-id">对话 ID：${esc(session.id)}<br>首次记录 ${esc(dateTime(session.first_seen))} · 最近记录 ${esc(dateTime(session.last_seen))}${session.parent_id ? `<br>父对话 ID：${esc(session.parent_id)}` : ''}</p></details></td></tr>`;
}
function renderSessions() {
  const focusedId = document.activeElement?.dataset?.sessionId;
  const sessions = state.data?.sessions || [];
  const term = state.search.trim().toLocaleLowerCase();
  const visible = term ? sessions.filter((s) => [s.title, s.model, ...(s.models || []), s.id].join(' ').toLocaleLowerCase().includes(term)) : [...sessions];
  visible.sort((a, b) => {
    if (state.sort === 'recent') return (new Date(b.last_seen).getTime() || 0) - (new Date(a.last_seen).getTime() || 0);
    if (state.sort === 'speed') return (known(average(b)) ? n(average(b)) : -Infinity) - (known(average(a)) ? n(average(a)) : -Infinity) || n(b.total_tokens) - n(a.total_tokens);
    return n(b[state.sort === 'output' ? 'output_tokens' : 'total_tokens']) - n(a[state.sort === 'output' ? 'output_tokens' : 'total_tokens']);
  });
  text('conversation-count', exact(sessions.length));
  text('table-count', term ? `找到 ${exact(visible.length)} / ${exact(sessions.length)} 个对话` : `共 ${exact(sessions.length)} 个主对话分组`);
  const size = 15;
  if (state.jumpToSession) {
    const index = visible.findIndex(row => row.id === state.jumpToSession);
    state.page = index < 0 ? 1 : Math.floor(index / size) + 1;
  }
  const pages = Math.ceil(visible.length / size);
  state.page = Math.min(state.page, pages || 1);
  $('pager').hidden = pages < 2;
  text('page-count', state.page + ' / ' + pages);
  $('prev-page').disabled = state.page <= 1;
  $('next-page').disabled = state.page >= pages;
  if (!visible.length) {
    $('sessions-body').innerHTML = `<tr><td colspan="6" class="table-empty">${term ? '没有找到匹配的对话。试试其他关键词。' : '当前筛选下没有对话记录。<br>可调整日期、统计对象、模型、代理工具或 会话来源。'}</td></tr>`;
    return;
  }
  $('sessions-body').innerHTML = visible.slice((state.page-1)*size, state.page*size).map((session, index) => {
    const open = state.expanded.has(session.id), detailId = `session-detail-${index}`;
    const title = session.title || '未命名对话';
    const model = session.model || session.models?.[0] || '未知模型';
    return `<tr class="session-row${open ? ' expanded' : ''}"><td><button class="session-title-button" type="button" data-session-id="${esc(session.id)}" aria-expanded="${open}"${open ? ` aria-controls="${detailId}"` : ''}><svg class="icon session-symbol" aria-hidden="true"><use href="#i-chat"/></svg><span><span class="session-name" title="${esc(title)}">${esc(title)}</span><span class="session-meta">${sourceBadges(session)}<span class="model-label">${esc(model)}</span>${n(session.child_count) ? `<span class="agent-label">${exact(session.child_count)} 个子会话</span>` : ''}</span></span><span class="expand-chevron" aria-hidden="true">›</span></button></td><td data-label="总 tokens" class="token-total" title="${exact(session.total_tokens)} tokens">${amount(session.total_tokens)}</td><td><span class="input-output"><span title="${exact(session.input_tokens)} tokens">${amount(session.input_tokens)}<small>输入</small></span><span title="${exact(session.output_tokens)} tokens">${amount(session.output_tokens)}<small>输出</small></span></span></td><td data-label="缓存输入" title="${exact(session.cached_input_tokens)} tokens">${amount(session.cached_input_tokens)}</td><td data-label="平均轮次速度" class="speed-cell"><strong>${speed(average(session))}</strong>${known(average(session)) ? '<small>tok/s</small>' : ''}</td><td data-label="最近活跃" class="last-seen">${esc(dateTime(session.last_seen))}</td></tr>${open ? detailRow(session, detailId) : ''}`;
  }).join('');
  if (focusedId) [...$('sessions-body').querySelectorAll('button[data-session-id]')].find((item) => item.dataset.sessionId === focusedId)?.focus({ preventScroll: true });
}
function renderSource(data) {
  const source = data.source || {};
  text('source-path', source.path || '—');
  const diagnostics = source.providers || {};
  text('source-providers', Object.entries(providerLabels).filter(([key]) => key !== 'all').map(([key, label]) => `${label}：${exact(diagnostics[key]?.files ?? (key === 'codex' ? source.files : 0))} 个文件 / 会话记录`).join(' · '));
  text('source-count', `${exact(source.files)} 个日志文件 · ${exact(source.sessions)} 个会话线程（全本机读取范围）`);
  text('source-timezone', data.timezone || '本机时区');
  const warnings = Array.isArray(source.warnings) ? source.warnings : [];
  text('source-capabilities', 'Codex、Claude Code、Gemini CLI 和 Antigravity 在有完整起止记录时统计轮次速度。OpenCode 1.x：仅用量；2.x 与 Z Code：仅可靠闭合成功轮次可测速。Gemini CLI、Antigravity 和 Z Code 的实时列表依据近期日志活动。OpenCode 仅展示历史数据。');
  text('source-status', warnings.length ? `${warnings.length} 条读取提示` : '读取正常');
  $('source-warnings').innerHTML = warnings.map((warning) => `<li>${esc(typeof warning === 'string' ? warning : JSON.stringify(warning))}</li>`).join('');
  if (source.speed_note) text('source-speed-note', source.speed_note);
}
function renderView(data) {
  switch (document.body.dataset.page) {
    case 'overview':
      renderChart(data);
      renderModels(data);
      if (data.daily.length > 1) renderHourly(data);
      renderWeek(data);
      break;
    case 'speed-section': renderSpeedTrend(data); renderSpeedFactors(data); break;
    case 'conversations': renderSessions(); break;
    case 'methodology': renderSource(data); break;
  }
}
function renderAll() {
  if (!state.data) return;
  renderContext(state.data);
  renderSummary(state.data);
  renderView(state.data);
}
function liveText(element, value) { const next = String(value ?? ''); if (element.textContent !== next) element.textContent = next; }
function liveTime(value) {
  if (!value) return '尚无记录';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '时间未知';
  try { return new Intl.DateTimeFormat('zh-CN', { timeZone: live.data?.timezone || state.data?.timezone || undefined, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }).format(date); }
  catch { return date.toLocaleString('zh-CN'); }
}
function renderLiveStatus() {
  const stale = Boolean(live.error);
  $('live-preview').classList.toggle('stale', stale || !state.autoRefresh);
  $('nav-live').hidden = stale || !live.data?.active_count || !state.autoRefresh;
  if (document.body.dataset.page === 'live-section') renderStatsTimestamp();
  const reading = live.data ? liveTime(live.data.generated_at).split(' ').pop() : '';
  text('preview-time', stale ? '数据已过期' : !state.autoRefresh ? '刷新已暂停' : '本轮平均估算 · ' + reading);
  $('live-section').classList.toggle('live-data-stale', stale);
  $('live-section').classList.toggle('live-paused', !state.autoRefresh);
  liveText($('live-status'), stale ? '更新失败 · 数据已过期' : !state.autoRefresh ? '自动刷新已暂停' : document.hidden ? '页面隐藏 · 暂停读取' : live.data ? '每 10 秒更新' : '正在连接…');
  $('live-error').hidden = !stale;
  if (stale) {
    const old = live.data ? `保留 ${liveTime(live.data.generated_at)} 的快照（${scopes[live.data.filters?.scope]?.label || '任务用量'} · ${live.data.filters?.model === 'all' ? '全部模型' : live.data.filters?.model || '全部模型'} · ${sourceFilterLabel(live.data.filters)}），以下数值不是当前速度。` : '尚无可显示的实时数据。';
    liveText($('live-error'), `实时更新失败。${old}请确认本地服务正在运行；检查启动终端是否已退出或关闭，并重新运行启动脚本后点击刷新。（${live.error}）`);
  }
  if (live.data) liveText($('live-updated-at'), `读取于 ${liveTime(live.data.generated_at)}${!state.autoRefresh ? ' · 数值已暂停' : ''}`);
}
function makeLiveCard(key) {
  const article = document.createElement('article');
  article.className = 'live-card';
  article.dataset.liveKey = key;
  article.innerHTML = '<div class="live-card-header"><div class="live-identity"><div class="live-title-row"><h3 data-live="title"></h3><span class="live-category" data-live="category"></span><span class="provider-badge" data-live="provider"></span><span class="origin-badge" data-live="origin"></span></div><p class="live-parent" data-live="parent"></p><p class="live-model" data-live="model"></p></div><span class="live-state-pill" data-live="status"></span></div><dl class="live-metrics"><div><dt>本轮已记录输出</dt><dd><strong data-live="output"></strong><span> tokens</span></dd><small data-live="requests"></small><small data-live="reasoning"></small></div><div><dt>本轮已耗时</dt><dd data-live="elapsed"></dd><small data-live="started"></small></div><div class="live-speed-metric"><dt>本轮平均 · 估算</dt><dd><strong data-live="average"></strong><span data-live="average-unit"></span></dd><small data-live="average-note"></small></div><div class="live-speed-metric"><dt data-live="rolling-label">近 60 秒记录速率</dt><dd><strong data-live="rolling"></strong><span data-live="rolling-unit"></span></dd><small data-live="rolling-note"></small></div></dl><div class="live-card-footer"><span data-live="usage"></span><span data-live="activity"></span></div>';
  const fields = Object.fromEntries([...article.querySelectorAll('[data-live]')].map((element) => [element.dataset.live, element]));
  const card = { article, fields };
  live.nodes.set(key, card);
  return card;
}
function mixedModelSelection(thread) {
  return thread.mixed_model && live.data.filters.model !== 'all';
}
function updateLiveCard(card, thread) {
  const { article, fields } = card;
  const active = thread.status === 'active';
  const hasUsage = n(thread.request_count) > 0;
  const mixed = mixedModelSelection(thread);
  article.classList.toggle('uncertain', !active);
  liveText(fields.title, thread.title || '未命名对话');
  fields.title.title = `${thread.title || '未命名对话'} · ${thread.thread_id}`;
  liveText(fields.category, categoryLabels[thread.category] || '对话');
  liveText(fields.provider, providerLabels[thread.provider || 'codex'] || '未知代理工具');
  liveText(fields.origin, originLabels[thread.origin] || originLabels.other);
  fields.origin.classList.toggle('linked', thread.origin !== 'other');
  fields.origin.title = thread.origin === 'other' ? otherHint : originHint;
  liveText(fields.reasoning, `推理输出：${reasoningText(thread)}`);
  fields.parent.hidden = !thread.root_id || thread.root_id === thread.thread_id;
  liveText(fields.parent, `所属主对话：${thread.root_title || thread.root_id || '未知'}`);
  liveText(fields.model, thread.model === 'unknown' ? '等待模型信息' : thread.models?.length ? thread.models.join(' / ') : thread.model || '模型尚未记录');
  liveText(fields.status, active ? thread.observed_start ? '最近活跃 · 部分时段' : '最近活跃' : '状态待确认');
  liveText(fields.output, amount(thread.output_tokens));
  fields.output.title = `${exact(thread.output_tokens)} tokens`;
  liveText(fields.requests, hasUsage ? `${exact(thread.request_count)} 条用量记录` : '等待首次用量写入');
  liveText(fields.elapsed, known(thread.elapsed_seconds) ? n(thread.elapsed_seconds) > 0 ? duration(thread.elapsed_seconds) : '0 秒' : '—');
  liveText(fields.started, `${thread.observed_start ? '从首次规划计时' : '开始于'} ${liveTime(thread.started_at)}`);
  const avgAvailable = active && hasUsage && known(thread.average_tps) && !mixed;
  const rollingAvailable = active && hasUsage && known(thread.rolling_tps);
  liveText(fields.average, avgAvailable ? speed(thread.average_tps) : active && !hasUsage ? '等待用量' : '—');
  liveText(fields['average-unit'], avgAvailable ? ' tok/s' : '');
  liveText(fields['average-note'], !active ? '长时间无更新，暂不测速' : mixed ? (thread.models?.includes('unknown') ? '部分记录缺少模型信息，无法拆分耗时' : '混合模型，无法拆分耗时') : hasUsage ? known(thread.average_tps) ? '已记录输出 ÷ 已耗时' : '缺少可靠轮次时间，未测速' : '响应结束后才有记录');
  liveText(fields['rolling-label'], thread.window_seconds < live.data.window_seconds
    ? '本轮至今记录速率' : `近 ${exact(live.data.window_seconds)} 秒记录速率`);
  liveText(fields.rolling, rollingAvailable ? speed(thread.rolling_tps) : active && !hasUsage ? '等待用量' : '—');
  liveText(fields['rolling-unit'], rollingAvailable ? ' tok/s' : '');
  const windowLength = thread.window_seconds < .1 ? '不足 0.1' : decimal(thread.window_seconds);
  let rollingNote = `${exact(thread.rolling_output_tokens)} tokens / ${windowLength} 秒窗口`;
  if (!active) rollingNote = '等待新的日志更新';
  else if (!hasUsage) rollingNote = '尚未收到本轮用量';
  else if (thread.rolling_output_tokens === null) rollingNote = '缺少响应完成时间，无法判断窗口内用量';
  else if (!rollingAvailable) rollingNote = '等待下一次读取';
  else if (thread.rolling_output_tokens === 0) rollingNote = '窗口内无新增记录 ≠ 已停止';
  liveText(fields['rolling-note'], rollingNote);
  liveText(fields.usage, `上次用量：${liveTime(thread.last_usage_at)}`);
  liveText(fields.activity, `上次日志：${liveTime(thread.last_activity_at)}`);
}
function renderLive() {
  if (!live.data) { renderLiveStatus(); return; }
  const data = live.data;
  const filters = data.filters || {};
  liveText($('live-filter-note'), `${scopes[filters.scope]?.label || '任务用量'} · ${filters.model === 'all' ? '全部模型' : filters.model || '全部模型'} · ${sourceFilterLabel(filters)} · 不受日期范围影响`);
  const threads = [...data.threads].sort((a, b) => String(a.started_at || '').localeCompare(String(b.started_at || '')) || String(a.thread_id).localeCompare(String(b.thread_id)));
  const active = threads.filter((thread) => thread.status === 'active');
  const uncertain = threads.filter((thread) => thread.status === 'uncertain');
  liveText($('live-count'), exact(active.length));
  text('nav-live', exact(active.length));
  $('live-preview').hidden = !active.length;
  $('preview-rows').innerHTML = active.slice(0,3).map(row =>
    `<a href="#live-section" class="preview-row"><span><i class="status-dot"></i>${esc(row.title || '未命名对话')}</span>
      <small>${esc(row.model === 'unknown' ? '等待模型信息' : row.model)} · ${esc(originLabels[row.origin] || originLabels.other)}</small><small>${duration(row.elapsed_seconds)}</small>
      <strong>${!row.request_count ? '等待用量' : known(row.average_tps) && !mixedModelSelection(row) ? speed(row.average_tps)+' tok/s' : '—'}</strong></a>`
  ).join('');
  liveText($('live-uncertain-count'), exact(uncertain.length));
  $('live-uncertain').hidden = !uncertain.length;
  $('live-empty').hidden = Boolean(active.length);
  const historyOnly = filters.provider === 'opencode';
  const recent = data.recent || [];
  $('live-recent').hidden = !recent.length;
  $('live-recent-list').innerHTML = recent.map((row) => `<div class="recent-turn">
    <div><strong>${esc(row.title)}</strong> ${sourceBadges(row)}<small>${row.observed_start ? '自动续跑 · 部分时段 · ' : ''}${esc(row.model)} · ${esc(liveTime(row.completed_at))}</small></div>
    <div><strong>${speed(row.average_tps)} tok/s</strong><small>${exact(row.output_tokens)} tokens · ${duration(row.seconds)}</small></div>
  </div>`).join('');
  liveText($('live-empty'), historyOnly ? `${providerLabels[filters.provider]} 的日志无法确认实时状态，请在历史统计中查看用量和可用的轮次速度。` : uncertain.length ? '没有检测到近期更新的运行中对话；可展开下方查看状态待确认的轮次。' : '当前筛选下，没有检测到近期更新且未结束的轮次。Gemini CLI 和 Antigravity 根据未结束轮次估算速度，短轮次可在「刚完成」查看。OpenCode 仅展示历史数据，Z Code 依据近期日志活动。');
  const visibleKeys = new Set();
  for (const [container, list] of [[$('live-threads'), active], [$('live-uncertain-threads'), uncertain]]) {
    let previous = null;
    for (const thread of list) {
      const key = `${thread.provider || 'codex'}:${thread.thread_id}:${thread.turn_id}`;
      visibleKeys.add(key);
      const card = live.nodes.get(key) || makeLiveCard(key);
      updateLiveCard(card, thread);
      const expected = previous ? previous.nextElementSibling : container.firstElementChild;
      if (expected !== card.article) container.insertBefore(card.article, expected);
      previous = card.article;
    }
  }
  for (const [key, card] of live.nodes) if (!visibleKeys.has(key)) { card.article.remove(); live.nodes.delete(key); }
  $('live-threads').setAttribute('aria-busy', 'false');
  const pendingNote = n(data.pending_model_count) ? `另有 ${exact(data.pending_model_count)} 个活跃对话尚未写入模型与用量，选择「全部模型」可查看。` : '';
  const staleNote = n(data.stale_count) ? `另有 ${exact(data.stale_count)} 个长期未更新的未结束轮次已隐藏。` : '';
  liveText($('live-state-note'), `“最近活跃”由未见结束事件且最近 ${decimal(n(data.fresh_seconds || 300) / 60)} 分钟内有日志更新推断，不能保证此刻仍在生成。${pendingNote}${staleNote}`);
  const warningMarkup = (data.warnings || []).map((warning) => `<li>${esc(typeof warning === 'string' ? warning : JSON.stringify(warning))}</li>`).join('');
  if ($('live-warnings').innerHTML !== warningMarkup) $('live-warnings').innerHTML = warningMarkup;
  renderLiveStatus();
}
async function loadLive() {
  const requested = { scope: state.scope, model: state.model, provider: state.provider, origin: state.origin };
  const requestId = ++live.requestId;
  live.controller?.abort();
  const controller = new AbortController();
  live.controller = controller;
  live.loading = true;
  if (!live.data) { $('live-threads').setAttribute('aria-busy', 'true'); liveText($('live-empty'), '正在读取当前轮次…'); }
  const timeout = setTimeout(() => controller.abort(), 45000);
  try {
    const response = await fetch(`/api/live?${queryParams(requested)}`, { cache: 'no-store', signal: controller.signal });
    if (!response.ok) {
      let message = `HTTP ${response.status}`;
      try { message = (await response.json()).error || message; } catch { /* Keep HTTP error. */ }
      throw new Error(message);
    }
    const data = await response.json();
    if (!Array.isArray(data?.threads) || !data.generated_at || !data.filters) throw new Error('实时数据格式不完整');
    if (requestId !== live.requestId) return;
    live.data = data;
    live.error = '';
    renderLive();
  } catch (error) {
    if (requestId !== live.requestId) return;
    live.error = error.name === 'AbortError' ? '读取超时' : error.message;
    renderLiveStatus();
    $('live-threads').setAttribute('aria-busy', 'false');
    if (!live.data) liveText($('live-empty'), '实时数据暂不可用，服务恢复后将重新读取。');
  } finally {
    clearTimeout(timeout);
    if (requestId === live.requestId) live.loading = false;
  }
}
function cancelLiveRequest() {
  ++live.requestId;
  live.controller?.abort();
  live.loading = false;
  $('live-threads').setAttribute('aria-busy', 'false');
  if (!live.data && !state.autoRefresh) liveText($('live-empty'), '读取已暂停。点击刷新可获取一次当前快照。');
}
function validDates() {
  if (state.days !== 'custom') return true;
  const span = (Date.parse(state.end) - Date.parse(state.start)) / 86400000;
  if (!Number.isFinite(span) || span < 0 || span >= 366) {
    state.draftDates = true;
    text('error-banner', span >= 366 ? '自选日期最多支持 366 天，请缩短日期范围。' : '请填写开始和结束日期，并确保开始日期不晚于结束日期。');
    $('error-banner').hidden = false;
    return false;
  }
  return true;
}
function validStats(data) {
  return data?.summary && Array.isArray(data.sessions) && Array.isArray(data.daily);
}
function renderStatsTimestamp() {
  if (document.body.dataset.page === 'live-section') {
    text('updated-at', live.data ? '实时读取 ' + liveTime(live.data.generated_at).split(' ').pop() : '尚无实时记录');
    return;
  }
  if (!state.data) { text('updated-at', '尚未更新'); return; }
  const label = state.preview ? '缓存生成于' : '最近更新';
  const timestamp = dateTime(state.data.generated_at || new Date().toISOString(), true).split(' ').pop();
  text('updated-at', `${label} ${timestamp}`);
}
function applyStats(data, requested, preview = false) {
  if (JSON.stringify(requested) !== JSON.stringify(state.applied)) {
    state.page = 1;
    state.allModels = false;
  }
  state.data = data;
  state.applied = { ...requested, scope: data.filters?.scope || requested.scope, model: data.filters?.model || requested.model, provider: data.filters?.provider || requested.provider, origin: data.filters?.origin || requested.origin };
  // Migrate saved effort-specific filters to the model name returned by the server.
  if (state.model === requested.model && state.model !== state.applied.model) {
    state.model = state.applied.model;
    savePreferences();
  }
  state.preview = preview;
  renderAll();
  renderStatsTimestamp();
}
async function loadPreview(params, requested, requestId, signal) {
  try {
    const response = await fetch(`/api/stats/preview?${params}`, { cache: 'no-store', signal });
    if (response.status !== 200) return;
    const data = await response.json();
    if (!signal.aborted && requestId === state.requestId && !state.data && validStats(data) && data.generated_at) {
      applyStats(data, requested, true);
    }
  } catch { /* The regular stats request reports any refresh failure. */ }
}
async function loadData({ preview = false } = {}) {
  if (!validDates()) return;
  const requested = selection();
  const requestId = ++state.requestId;
  if (state.controller) state.controller.abort();
  const controller = new AbortController();
  state.controller = controller;
  state.loading = true;
  $('pending-status').hidden = false;
  text('pending-status', '正在更新…');
  $('refresh-button').classList.add('loading');
  $('refresh-button').disabled = true;
  $('refresh-button').setAttribute('aria-busy', 'true');
  const timeout = setTimeout(() => controller.abort(), 45000);
  const params = queryParams(requested);
  const previewRequest = preview ? loadPreview(params, requested, requestId, controller.signal) : null;
  try {
    const response = await fetch(`/api/stats?${params}`, { cache: 'no-store', signal: controller.signal });
    if (!response.ok) {
      let message = `HTTP ${response.status}`;
      try { const problem = await response.json(); message = problem.error || message; } catch { /* Non-JSON error. */ }
      if (requestId !== state.requestId) return;
      if (response.status === 400) {
        state.draftDates = requested.days === 'custom';
        text('connection-status', '已连接 · 请调整筛选');
        $('status-dot').classList.remove('offline');
        text('error-banner', `${message}。${state.data ? '当前仍显示上次成功加载的统计。' : '请调整筛选后重试。'}`);
        $('error-banner').hidden = false;
        $('metrics').setAttribute('aria-busy', 'false');
        return;
      }
      throw new Error(message);
    }
    const data = await response.json();
    if (!validStats(data)) throw new Error('数据格式不完整');
    if (requestId !== state.requestId) return;
    if (previewRequest) controller.abort();
    const newDates = requested.days === 'custom' && (state.applied?.days !== 'custom' ||
      requested.start !== state.applied?.start || requested.end !== state.applied?.end);
    applyStats(data, requested);
    if (newDates) savePreferences();
    state.draftDates = false;
    $('error-banner').hidden = true;
    text('connection-status', state.autoRefresh ? '本机已连接' : '刷新已暂停');
    $('status-dot').classList.remove('offline');
  } catch (error) {
    if (requestId !== state.requestId) return;
    text('connection-status', '连接暂时中断');
    $('status-dot').classList.add('offline');
    const saved = state.preview ? '当前仍展示缓存预览。' : state.data ? `当前仍展示：${filtersLabel(state.applied, state.data.range)}。导出也使用此数据筛选。` : '';
    text('error-banner', `更新失败。${saved}请确认本地服务正在运行；检查启动终端是否已退出或关闭，并重新运行启动脚本后点击刷新。${error.name === 'AbortError' ? '读取超时，首次载入大量日志可能需要更长时间。' : `（${error.message}）`}`);
    $('error-banner').hidden = false;
    if (!state.data) {
      text('active-filters', '尚未加载统计数据');
      text('scope-description', '连接恢复后再展示统计范围');
      $('daily-chart').innerHTML = '<div class="chart-placeholder">暂无数据，请恢复本地服务后刷新。</div>';
      $('speed-trend-chart').innerHTML = '<div class="chart-placeholder">暂无数据，请恢复本地服务后刷新。</div>';
      text('factor-selection', '暂无数据，请恢复本地服务后刷新。');
      $('hourly-chart').innerHTML = '<div class="chart-placeholder">暂无数据，请恢复本地服务后刷新。</div>';
      text('week-comparison', '暂无数据，请恢复本地服务后刷新。');
      $('sessions-body').innerHTML = '<tr><td colspan="6" class="table-empty">尚未成功读取本地会话日志。</td></tr>';
      text('models-list', '等待连接恢复');
      $('metrics').setAttribute('aria-busy', 'false');
    }
  } finally {
    if (previewRequest) previewRequest.then(() => clearTimeout(timeout));
    else clearTimeout(timeout);
    if (requestId === state.requestId) {
      state.loading = false;
      $('pending-status').hidden = true;
      $('refresh-button').classList.remove('loading');
      $('refresh-button').disabled = false;
      $('refresh-button').setAttribute('aria-busy', 'false');
    }
  }
}
function cancelDataRequest() {
  ++state.requestId;
  state.controller?.abort();
  if (state.loading) {
    state.loading = false;
    $('pending-status').hidden = true;
    $('refresh-button').classList.remove('loading');
    $('refresh-button').disabled = false;
    $('refresh-button').setAttribute('aria-busy', 'false');
  }
}
function showDateDraft() {
  cancelDataRequest();
  state.draftDates = true;
  $('pending-status').hidden = false;
  text('pending-status', '日期尚未应用，当前仍显示上一次的统计');
}
function localDate(date) { return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`; }
const now = new Date();
if (!state.end) state.end = localDate(now);
if (!state.start) { const before = new Date(now); before.setDate(before.getDate() - 6); state.start = localDate(before); }
$('range-select').value = state.days;
$('scope-select').value = state.scope;
$('provider-select').value = state.provider;
$('origin-select').innerHTML = Object.entries(originLabels).filter(([key]) => key !== 'mixed')
  .map(([key, label]) => `<option value="${key}">${label}</option>`).join('');
$('origin-select').value = state.origin;
$('sort-select').value = state.sort;
$('number-format').value = state.numberFormat;
$('model-metric').value = state.modelMetric;
$('auto-refresh').checked = state.autoRefresh;
$('start-date').value = state.start;
$('end-date').value = state.end;
$('custom-dates').hidden = state.days !== 'custom';
if (state.model !== 'all') { const option = document.createElement('option'); option.value = state.model; option.textContent = state.model; $('model-select').append(option); }
$('model-select').value = state.model;
function resetFilters(today) {
  state.days = today ? '1' : '7';
  $('range-select').value = state.days;
  $('custom-dates').hidden = true;
  state.draftDates = false;
  for (const name of ['scope', 'model', 'provider', 'origin']) {
    state[name] = !today && name === 'scope' ? 'task' : 'all';
    $(`${name}-select`).value = state[name];
  }
  state.speedModel = 'follow';
  state.factorModel = null;
  state.search = $('search-input').value = '';
  state.page = 1;
  savePreferences();
  loadLive();
  loadData();
}
$('show-today').addEventListener('click', () => resetFilters(true));
$('reset-filters').addEventListener('click', () => resetFilters(false));
$('range-select').addEventListener('change', (event) => {
  state.days = event.target.value;
  $('custom-dates').hidden = state.days !== 'custom';
  savePreferences();
  if (state.days === 'custom') { showDateDraft(); return; }
  state.draftDates = false;
  loadData();
});
$('filters-form').addEventListener('submit', (event) => { event.preventDefault(); state.start = $('start-date').value; state.end = $('end-date').value; if (!validDates()) return; state.draftDates = false; savePreferences(); loadData(); });
['start-date', 'end-date'].forEach((id) => $(id).addEventListener('input', showDateDraft));
['scope', 'model', 'provider', 'origin'].forEach((name) => $(`${name}-select`).addEventListener('change', (event) => { state[name] = event.target.value; savePreferences(); loadLive(); if (!state.draftDates) loadData(); }));
$('number-format').addEventListener('change', (event) => {
  state.numberFormat = event.target.value;
  savePreferences();
  renderAll();
  renderLive();
});
$('model-metric').addEventListener('change', (event) => { state.modelMetric = event.target.value; savePreferences(); if (state.data) renderModels(state.data); });
document.querySelectorAll('[data-chart-metric]').forEach((button) => button.addEventListener('click', () => { state.chartMetric = button.dataset.chartMetric; savePreferences(); if (state.data) renderChart(state.data); }));
$('factor-model-select').addEventListener('change', (event) => { state.factorModel = event.target.value; if (state.data) renderSpeedFactors(state.data); });
$('speed-model-select').addEventListener('change', (event) => { state.speedModel = event.target.value; state.speedModelReset = false; if (state.data) renderSpeedTrend(state.data); });
document.querySelectorAll('[data-speed-metric]').forEach((button) => button.addEventListener('click', () => { state.speedMetric = button.dataset.speedMetric; if (state.data) renderSpeedTrend(state.data); }));
document.querySelectorAll('[data-hour-metric]').forEach((button) => button.addEventListener('click', () => { state.hourMetric = button.dataset.hourMetric; if (state.data) renderHourly(state.data); }));
$('refresh-button').addEventListener('click', () => { loadLive(); if (state.draftDates) { state.start = $('start-date').value; state.end = $('end-date').value; } if (validDates()) { state.draftDates = false; savePreferences(); loadData(); } });
$('auto-refresh').addEventListener('change', (event) => {
  state.autoRefresh = event.target.checked;
  savePreferences();
  if (state.data && !state.preview && !$('status-dot').classList.contains('offline')) text('connection-status', state.autoRefresh ? '本机已连接' : '刷新已暂停');
  if (state.data) renderStatsTimestamp();
  if (state.autoRefresh) {
    if (!document.hidden) { loadLive(); if (!state.loading && !state.draftDates) loadData(); }
  } else {
    // Let a user-initiated filter change finish before pausing background refresh.
    if (live.data && ['scope','model','provider','origin'].every(key => state[key] === live.data.filters[key])) cancelLiveRequest();
    if (state.data && JSON.stringify(selection()) === JSON.stringify(state.applied)) cancelDataRequest();
  }
  renderLiveStatus();
});
$('export-type').addEventListener('change', updateExport);
$('export-button').addEventListener('click', (event) => { if (!state.data || state.preview) event.preventDefault(); });
$('search-input').addEventListener('input', (event) => { state.page = 1; state.search = event.target.value; if (state.data) renderSessions(); });
$('sort-select').addEventListener('change', (event) => { state.page = 1; state.sort = event.target.value; savePreferences(); if (state.data) renderSessions(); });
$('sessions-body').addEventListener('click', (event) => {
  const row = event.target.closest('.session-row');
  if (!row || (event.detail && window.getSelection()?.toString())) return;
  const button = row.querySelector('button[data-session-id]');
  if (!button) return;
  const id = button.dataset.sessionId;
  if (state.expanded.has(id)) state.expanded.delete(id); else state.expanded.add(id);
  renderSessions();
  [...$('sessions-body').querySelectorAll('button[data-session-id]')].find((item) => item.dataset.sessionId === id)?.focus({ preventScroll: true });
});
$('sessions-body').addEventListener('toggle', (event) => { const detail = event.target; if (!detail.matches?.('[data-turn-details]')) return; if (detail.open) state.expandedTurns.add(detail.dataset.turnDetails); else state.expandedTurns.delete(detail.dataset.turnDetails); }, true);
const pages = {
  overview: ['用量总览',''],
  'live-section': ['实时监测','按最近日志活动估算速度，实时数据不受日期范围影响。'],
  'speed-section': ['速度分析','按轮次完成日期统计，耗时包含思考、工具执行与等待。'],
  conversations: ['对话记录','子代理和自动审批归入主对话，可展开查看逐轮明细。'],
  methodology: ['统计说明','数据来自本机保存的日志，按面板时区统计。']
};
function renderPage() {
  const hash = location.hash.slice(1);
  const page = Object.hasOwn(pages,hash) ? hash : 'overview';
  const [name,caption] = pages[page];
  document.body.dataset.page = page;
  document.querySelectorAll('[data-view]').forEach(section => { section.hidden = section.id !== page; });
  document.querySelectorAll('.topbar a').forEach(link => {
    if (link.hash === '#'+page) link.setAttribute('aria-current','page');
    else link.removeAttribute('aria-current');
  });
  text('page-heading', name);
  document.title = name+' · Codex Pulse';
  $('overview-meta').hidden = page!=='overview';
  $('page-caption').hidden = !caption;
  text('page-caption',caption);
  $('filters-form').hidden = page === 'methodology';
  renderStatsTimestamp();
  if (state.draftDates) $('pending-status').hidden = page === 'live-section' || page === 'methodology';
  $('chart-tip').hidden = true;
  if (state.data) renderView(state.data);
  window.scrollTo(0,0);
  if (page === 'conversations' && state.jumpToSession) {
    const target = [...$('sessions-body').querySelectorAll('[data-session-id]')].find(row => row.dataset.sessionId === state.jumpToSession);
    state.jumpToSession = null;
    target?.focus({preventScroll:true});
    target?.scrollIntoView({block:'start'});
  }
}
function setTheme(dark) {
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
  $('theme').setAttribute('aria-pressed', String(dark));
  $('theme').title = dark ? '切换到浅色模式' : '切换到深色模式';
}
try { setTheme(localStorage.getItem('codex-pulse-theme') === 'dark'); } catch { setTheme(false); }
$('theme').addEventListener('click', () => {
  setTheme(document.documentElement.dataset.theme !== 'dark');
  try { localStorage.setItem('codex-pulse-theme',document.documentElement.dataset.theme); } catch { /* optional */ }
});
$('more-filters').addEventListener('click', () => {
  const open = $('filters-form').classList.toggle('open');
  $('more-filters').setAttribute('aria-expanded',String(open));
});
for (const [btn,delta] of [['prev-page',-1],['next-page',1]]) {
  $(btn).addEventListener('click',()=>{
    state.page += delta;
    renderSessions();
    $('conversations').scrollIntoView({block:'start'});
  });
}
document.querySelectorAll('.topbar a').forEach(link => link.addEventListener('click', event => {
  if (link.hash === location.hash) {
    event.preventDefault();
    window.scrollTo(0,0);
  }
}));
window.addEventListener('hashchange',renderPage);
renderPage();
let resizeTimer;
window.addEventListener('resize', () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => {
    if (!state.data) return;
    if (!$('overview').hidden) { renderChart(state.data); renderHourly(state.data); }
    if (!$('speed-section').hidden) renderSpeedTrend(state.data);
  },120);
});

document.addEventListener('visibilitychange', () => {
  if (document.hidden) cancelLiveRequest();
  else if (state.autoRefresh) { loadLive(); if (!state.loading && !state.draftDates) loadData(); }
  renderLiveStatus();
});
setInterval(() => { if (!document.hidden && state.autoRefresh && !state.loading && !state.draftDates) loadData(); }, 15000);
setInterval(() => { if (!document.hidden && state.autoRefresh && !live.loading) loadLive(); }, 10000);
loadData({ preview: true });
loadLive();
