const API_BASE = (window.AMAZON_BUY_TRIGGER_API || '').replace(/\/$/, '');
const API_AVAILABLE = Boolean(API_BASE) || ['localhost', '127.0.0.1'].includes(window.location.hostname);
const apiUrl = (path) => `${API_BASE}${path}`;
const savedKeepaKey = () => localStorage.getItem('amazon-buy-trigger-keepa-key') || '';
const apiFetch = (path, options = {}) => {
  const headers = new Headers(options.headers || {});
  const key = savedKeepaKey();
  if (key) headers.set('X-Keepa-Key', key);
  return fetch(apiUrl(path), {...options, headers});
};
const state = { rows: [], filename: '', keepaConfigured: false, expanded: new Set(), jobId: null, jobVersion: -1, pollTimer: null };
const $ = (id) => document.getElementById(id);
const money = (value) => value == null ? '—' : `$${Number(value).toFixed(2)}`;
const count = (value) => value == null ? '—' : Number(value).toLocaleString();

function baseFilteredRows() {
  const query = $('search-input').value.trim().toLowerCase();
  const category = $('category-filter').value;
  const stockOnly = $('stock-only').checked;
  return state.rows.filter(row => {
    const haystack = [row.brand, row.title, row.category, row.product_id, row.upc].join(' ').toLowerCase();
    return (!query || haystack.includes(query)) && (!category || row.category === category) && (!stockOnly || Number(row.qav || 0) > 0);
  });
}

function filteredRows() {
  const brand = $('brand-filter').value;
  return baseFilteredRows().filter(row => !brand || row.brand === brand);
}

function refreshBrandFilter() {
  const selected = $('brand-filter').value;
  const brands = [...new Set(baseFilteredRows().map(row => row.brand).filter(Boolean))].sort();
  if (selected && !brands.includes(selected)) {
    $('brand-filter').value = '';
  }
  $('brand-filter').innerHTML = '<option value="">All brands</option>' + brands.map(brand => `<option value="${escapeHtml(brand)}">${escapeHtml(brand)}</option>`).join('');
  $('brand-filter').value = brands.includes(selected) ? selected : '';
}

function render() {
  refreshBrandFilter();
  const rows = filteredRows();
  $('match-count').textContent = count(rows.length);
  $('unit-count').textContent = rows.some(row => row.quantity_unknown) ? '—' : count(rows.reduce((sum, row) => sum + (Number(row.qav) || 0), 0));
  $('enriched-count').textContent = count(rows.filter(row => row.keepa).length);
  $('result-caption').textContent = state.rows.length ? `${count(rows.length)} matching products from ${state.filename}` : 'Upload a workbook to begin.';
  $('clear-button').style.visibility = $('search-input').value ? 'visible' : 'hidden';
  const body = $('results-body');
  if (!rows.length) {
    body.innerHTML = `<tr class="empty"><td colspan="9"><div class="empty-state"><span>⌕</span><h3>${state.rows.length ? 'No products match that search' : 'Search your uploaded catalog'}</h3><p>${state.rows.length ? 'Try a broader brand, title, or category.' : 'Your matching products will appear here.'}</p></div></td></tr>`;
    return;
  }
  body.innerHTML = rows.map(row => {
    const k = row.keepa;
    const subtitle = [row.brand, row.category].filter(Boolean).join(' · ');
    const expanded = state.expanded.has(row.id);
    const excluded = Boolean(row.keepa_excluded);
    const offerCount = k?.offers?.length || 0;
    const sellerDetails = expanded ? `<tr class="seller-detail"><td colspan="9"><div class="seller-panel">${profitabilityPanel(row, k)}<div class="seller-panel-head"><strong>Offers returned by Keepa</strong><span>${count(offerCount)} live offers · stock data may be unavailable</span></div>${offerCount ? `<div class="seller-grid"><div class="seller-grid-head"><span>SELLER</span><span>QTY</span><span>PRICE</span><span>FULFILLMENT</span></div>${k.offers.map(offer => `<div class="seller-grid-row"><span><strong>${escapeHtml(offer.seller_name || offer.seller_id || 'Unknown seller')}</strong>${offer.is_amazon ? '<em>Amazon</em>' : ''}</span><span>${offer.quantity == null ? '<span class="dash">—</span>' : count(offer.quantity)}</span><span>${offer.price == null ? '<span class="dash">—</span>' : money((offer.price || 0) + (offer.shipping || 0))}</span><span>${offer.is_fba ? 'FBA' : offer.is_prime ? 'Prime' : 'FBM'}</span></div>`).join('')}</div>` : '<div class="seller-empty">No current offer details were returned for this product.</div>'}</div></td></tr>` : '';
    const priceLabel = k?.price_source === 'third_party' ? 'lowest 3P' : 'Amazon';
    const unitUpc = row.keepa_upc && row.keepa_upc !== row.upc ? ` · Alternate UPC ${escapeHtml(row.keepa_upc)}` : '';
    const keepaEan = k?.ean ? ` · Keepa EAN ${escapeHtml(k.ean)}` : '';
    return `<tr><td class="keepa-exclude-cell"><button class="keepa-exclude-button${excluded ? ' is-excluded' : ''}" data-keepa-exclude-id="${row.id}" title="${excluded ? 'Include in Keepa query' : 'Exclude from Keepa query'}" aria-label="${excluded ? 'Include in Keepa query' : 'Exclude from Keepa query'}">${excluded ? '+' : '−'}</button></td><td><div class="product">${row.image ? `<img class="thumb" src="${row.image}" alt="">` : '<div class="thumb"></div>'}<div><div class="product-name">${escapeHtml(row.title)}</div><div class="product-meta">${escapeHtml(subtitle)}${row.upc ? ` · UPC ${escapeHtml(row.upc)}` : ''}${unitUpc}${keepaEan}</div></div></div></td><td class="qty">${row.quantity_unknown ? '<span class="badge">In stock</span>' : count(row.qav)}</td><td class="price">${money(row.sale_price)}</td><td>${k?.amazon_price != null ? `<a class="amazon-link" href="${k.url}" target="_blank" rel="noreferrer">${money(k.amazon_price)} ↗</a><small class="price-source">${priceLabel}</small>` : '<span class="dash">—</span>'}</td><td>${k?.monthly_sold != null ? `<span class="badge">${count(k.monthly_sold)}</span>` : '<span class="dash">—</span>'}</td><td>${k?.sellers != null ? `<span class="badge orange">${count(k.sellers)}</span>` : '<span class="dash">—</span>'}</td><td>${k?.amazon_seller == null ? '<span class="dash">—</span>' : k.amazon_seller ? '<span class="badge amazon-yes">Yes</span>' : '<span class="badge amazon-no">No</span>'}</td><td><button class="expand-button" data-row-id="${row.id}" aria-expanded="${expanded}">${expanded ? '−' : '+'}</button></td></tr>${sellerDetails}`;
  }).join('');
}

function escapeHtml(value) { return String(value ?? '').replace(/[&<>'"]/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#039;','"':'&quot;'}[char])); }

function profitabilityValues(cost, sale, shipping) {
  const referralRate = 0.15;
  const fixedFee = 0.88;
  const referralFee = sale * referralRate;
  const amazonFees = referralFee + fixedFee;
  const totalFees = shipping + amazonFees;
  const profit = sale - cost - totalFees;
  const roi = cost ? (profit / cost) * 100 : 0;
  const margin = sale ? (profit / sale) * 100 : 0;
  const breakeven = (cost + shipping + fixedFee) / (1 - referralRate);
  const payout = sale - referralFee;
  const maxCost = (sale - totalFees) / 1.25;
  return { shipping, referralRate, fixedFee, amazonFees, totalFees, profit, roi, margin, breakeven, payout, maxCost };
}

function profitabilityStats(values) {
  const tone = values.profit >= 0 ? 'profit-positive' : 'profit-negative';
  return `<div class="${tone}"><span>PROFIT</span><strong>${money(values.profit)}</strong></div><div class="${tone}"><span>ROI</span><strong>${values.roi.toFixed(2)}%</strong></div><div class="${tone}"><span>PROFIT MARGIN</span><strong>${values.margin.toFixed(2)}%</strong></div><div><span>BREAK-EVEN</span><strong>${money(values.breakeven)}</strong></div><div><span>AMAZON FEES</span><strong>${money(values.amazonFees)}</strong></div><div><span>TOTAL FEES</span><strong>${money(values.totalFees)}</strong></div><div><span>EST. PAYOUT</span><strong>${money(values.payout)}</strong></div><div><span>MAX COST @ 25% ROI</span><strong>${money(values.maxCost)}</strong></div>`;
}

function profitabilityPanel(row, keepa) {
  const defaults = { cost: Number(row.sale_price), sale: keepa?.amazon_price == null ? NaN : Number(keepa.amazon_price), shipping: 12 };
  const values = state.profitOverrides?.[row.id] || defaults;
  const cost = Number(values.cost);
  const sale = Number(values.sale);
  const shipping = Number(values.shipping);
  if (!Number.isFinite(cost) || !Number.isFinite(sale)) return '<div class="profit-empty">Profitability appears after Keepa returns an Amazon price.</div>';
  const calculated = profitabilityValues(cost, sale, shipping);
  return `<div class="profitability" data-profit-row-id="${row.id}"><div class="profit-title"><strong>Profitability estimate</strong><span>15% referral fee · $0.88 fixed fee</span></div><div class="profit-inputs"><div><label>Cost price <small>spreadsheet Sale Price</small></label><input class="profit-input" data-profit-field="cost" type="number" min="0" step="0.01" value="${cost.toFixed(2)}"></div><div><label>Sale price <small>Keepa Amazon price</small></label><input class="profit-input" data-profit-field="sale" type="number" min="0" step="0.01" value="${sale.toFixed(2)}"></div><div><label>Shipping</label><input class="profit-input" data-profit-field="shipping" type="number" min="0" step="0.01" value="${shipping.toFixed(2)}"></div></div><div class="profit-stats">${profitabilityStats(calculated)}</div></div>`;
}

function updateProfitability(rowId, panel) {
  const values = {};
  panel.querySelectorAll('.profit-input').forEach(input => { values[input.dataset.profitField] = Number(input.value); });
  state.profitOverrides = state.profitOverrides || {};
  state.profitOverrides[rowId] = values;
  if (Object.values(values).every(value => Number.isFinite(value))) panel.querySelector('.profit-stats').innerHTML = profitabilityStats(profitabilityValues(values.cost, values.sale, values.shipping));
}

function localNumber(value) {
  if (value == null || value === '' || value === '-') return null;
  const parsed = Number(String(value).replace(/[$,]/g, '').trim());
  return Number.isFinite(parsed) ? parsed : null;
}

function individualUpc(value) {
  const digits = String(value ?? '').replace(/\D/g, '');
  if (digits.length !== 14) return null;
  if (!digits.startsWith('10')) return null;
  const base = digits.slice(2, 13);
  const total = [...base].reduce((sum, digit, index) => sum + Number(digit) * (index % 2 === 0 ? 3 : 1), 0);
  return `${base}${(10 - (total % 10)) % 10}`;
}

function rowIdentifier(row) {
  return keepaIdentifier(row.upc || row.keepa_upc || row.product_id);
}

function alternateRowIdentifier(row) {
  const alternate = keepaIdentifier(row.keepa_upc);
  return alternate && alternate !== rowIdentifier(row) ? alternate : null;
}

function localWorkbookRows(workbook) {
  const headers = { category: 'Category -', upc: 'Upc+Chk Digit', product_id: 'Product ID', brand: 'Brand', title: 'Title', sale_price: 'Sale Price', qav: 'QAV', msrp: 'MSRP', map_price: 'Map Price Amt', image: 'Link to Image' };
  const middletonHeaders = { product_id: 'ItemID', title: 'ShortDesc', msrp: 'MSRP', category: 'Product Type', upc: 'UPC' };
  const skuHeaders = { product_id: 'Item No.', title: 'Name', availability: 'Availability', upc: 'UPC', map_price: 'Map', price_per_piece: 'Price Per Piece', original_price_per_piece: 'Original Price Per Piece', sale_price_per_piece: 'Sale Price Per Piece', image: 'Image', brand: 'Company', category: 'Product Type' };
  const webamiHeaders = { upc: 'UPC', title: 'Item Name', msrp: 'MSRP' };
  const rows = [];
  workbook.SheetNames.forEach(sheetName => {
    const values = XLSX.utils.sheet_to_json(workbook.Sheets[sheetName], { header: 1, defval: null });
    if (!values.length) return;
    let headerIndex = -1;
    let indexes = {};
    let middleton = false;
    let skuFormat = false;
    let webamiFormat = false;
    values.slice(0, 20).some((headerRow, index) => {
      const sourceHeaders = headerRow.map(value => String(value ?? '').replace(/\n/g, ' ').trim());
      const standardIndexes = Object.fromEntries(Object.entries(headers).filter(([, header]) => sourceHeaders.includes(header)).map(([name, header]) => [name, sourceHeaders.indexOf(header)]));
      const middletonIndexes = Object.fromEntries(Object.entries(middletonHeaders).filter(([, header]) => sourceHeaders.includes(header)).map(([name, header]) => [name, sourceHeaders.indexOf(header)]));
      const skuIndexes = Object.fromEntries(Object.entries(skuHeaders).filter(([, header]) => sourceHeaders.includes(header)).map(([name, header]) => [name, sourceHeaders.indexOf(header)]));
      const webamiIndexes = Object.fromEntries(Object.entries(webamiHeaders).filter(([, header]) => sourceHeaders.includes(header)).map(([name, header]) => [name, sourceHeaders.indexOf(header)]));
      const warehouseIndexes = sourceHeaders.map((header, index) => header && index > (middletonIndexes.upc ?? -1) ? index : -1).filter(index => index >= 0);
      if (warehouseIndexes.length) middletonIndexes.availability = warehouseIndexes[warehouseIndexes.length - 1];
      if (['title', 'brand', 'qav'].every(name => name in standardIndexes)) {
        headerIndex = index; indexes = standardIndexes; return true;
      }
      if (['title', 'product_id', 'availability', 'upc', 'brand'].every(name => name in skuIndexes)) {
        headerIndex = index; indexes = skuIndexes; skuFormat = true; return true;
      }
      if (['title', 'upc', 'msrp'].every(name => name in webamiIndexes)) {
        headerIndex = index; indexes = webamiIndexes; webamiFormat = true; return true;
      }
      if (['title', 'upc', 'availability'].every(name => name in middletonIndexes)) {
        headerIndex = index; indexes = middletonIndexes; middleton = true; return true;
      }
      return false;
    });
    if (headerIndex < 0) return;
    values.slice(headerIndex + 1).forEach(source => {
      const title = source[indexes.title] ?? '';
      const brand = middleton || webamiFormat ? '' : source[indexes.brand] ?? '';
      if (!title && !brand) return;
      const available = skuFormat ? String(source[indexes.availability] ?? '').trim().toLowerCase() === 'in stock' : null;
      const qav = middleton || webamiFormat ? 1 : skuFormat ? (available ? 1 : 0) : localNumber(source[indexes.qav]);
      const salePrice = skuFormat
        ? localNumber(source[indexes.sale_price_per_piece] ?? source[indexes.price_per_piece] ?? source[indexes.original_price_per_piece])
        : webamiFormat
        ? localNumber(source[indexes.msrp])
        : localNumber(source[indexes.sale_price] ?? source[indexes.msrp]);
      const msrp = skuFormat
        ? localNumber(source[indexes.original_price_per_piece] ?? source[indexes.price_per_piece])
        : webamiFormat
        ? localNumber(source[indexes.msrp])
        : localNumber(source[indexes.msrp]);
      rows.push({
        id: rows.length, sheet: sheetName, category: webamiFormat ? '' : source[indexes.category] ?? '', upc: source[indexes.upc] ?? null,
        keepa_upc: middleton || skuFormat ? individualUpc(source[indexes.upc]) : null, product_id: webamiFormat ? source[indexes.upc] ?? null : source[indexes.product_id] ?? null, brand: String(brand), title: String(title), qav, quantity_unknown: middleton || webamiFormat || (skuFormat && available),
        sale_price: salePrice, msrp, map_price: localNumber(source[indexes.map_price]),
        image: source[indexes.image] ?? null, keepa: null
      });
    });
  });
  return rows;
}

function setRows(rows, filename) {
  state.rows = rows.map(row => {
    if (!row.quantity_unknown || row.brand || !row.upc) return row;
    const alternate = individualUpc(row.upc);
    return alternate !== row.keepa_upc ? {...row, keepa_upc: alternate, keepa: null} : row;
  }); state.filename = filename;
  try {
    const savedRows = rows.map(({ image, keepa, ...row }) => row);
    localStorage.setItem('amazon-buy-trigger-catalog', JSON.stringify({ rows: savedRows, filename }));
  } catch (error) {
    localStorage.removeItem('amazon-buy-trigger-catalog');
  }
  $('upload-status').textContent = `${count(rows.length)} products loaded`;
  $('keepa-button').disabled = false;
  const categories = [...new Set(rows.map(row => row.category).filter(Boolean))].sort();
  $('category-filter').innerHTML = '<option value="">All categories</option>' + categories.map(category => `<option>${escapeHtml(category)}</option>`).join('');
  render();
}

function persistCatalog() {
  try {
    const savedRows = state.rows.map(({ image, keepa, ...row }) => row);
    localStorage.setItem('amazon-buy-trigger-catalog', JSON.stringify({ rows: savedRows, filename: state.filename }));
  } catch (error) {
    localStorage.removeItem('amazon-buy-trigger-catalog');
  }
}

async function upload(file) {
  if (!API_AVAILABLE) {
    if (!window.XLSX) throw new Error('The workbook reader could not load. Refresh the page and try again.');
    $('upload-status').textContent = `Reading ${file.name}…`;
    const isDelimited = file.name.toLowerCase().endsWith('.tsv') || file.name.toLowerCase().endsWith('.txt');
    const workbook = isDelimited
      ? XLSX.read(await file.text(), { type: 'string', FS: '\t' })
      : XLSX.read(await file.arrayBuffer(), { type: 'array' });
    const rows = localWorkbookRows(workbook);
    if (!rows.length) throw new Error('No usable product rows were found. The workbook needs Title, Brand, and QAV columns.');
    setRows(rows, file.name);
    $('keepa-error').textContent = savedKeepaKey() ? '' : 'Workbook loaded. Add your Keepa API key to query Keepa.';
    return;
  }
  $('upload-status').textContent = `Reading ${file.name}…`;
  const response = await apiFetch('/api/upload', { method: 'POST', headers: { 'Content-Type': 'application/octet-stream', 'X-Filename': file.name }, body: file });
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || 'Upload failed');
  setRows(payload.rows, payload.filename);
}

function updateKeepaProgress(job) {
  if (!job) return;
  if (job.status === 'waiting') {
    const seconds = Math.max(0, Math.ceil((Number(job.retry_at || 0) * 1000 - Date.now()) / 1000));
    $('api-state').textContent = `Keepa waiting · ${count(job.matched)} matched · retrying in ${seconds}s`;
    $('keepa-error').textContent = job.error || 'Waiting for Keepa tokens to refill.';
  } else if (job.status === 'loading' || job.status === 'queued') {
    $('api-state').textContent = `Keepa loading · ${count(job.processed)} of ${count(job.total)} queried · ${count(job.matched)} matched`;
    $('keepa-error').textContent = '';
  } else if (job.status === 'complete') {
    $('api-state').textContent = `${count(job.matched)} products enriched`;
    $('keepa-error').textContent = '';
  } else if (job.status === 'error') {
    $('api-state').textContent = 'Keepa stopped with an error';
    $('keepa-error').textContent = job.error || 'Keepa request failed';
  }
}

async function pollKeepa() {
  if (!state.jobId) return;
  try {
    const response = await apiFetch(`/api/keepa/status?job=${encodeURIComponent(state.jobId)}&version=${state.jobVersion}`);
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || 'Keepa status failed');
    const job = payload.job;
    if (payload.rows) {
      state.rows = payload.rows;
      state.jobVersion = job.version;
      render();
    }
    updateKeepaProgress(job);
    const active = ['queued', 'loading', 'waiting'].includes(job.status);
    $('keepa-button').disabled = active;
    if (active) {
      $('keepa-button').textContent = job.status === 'waiting' ? 'Waiting for Keepa…' : 'Loading Keepa…';
      state.pollTimer = setTimeout(pollKeepa, job.status === 'waiting' ? 1000 : 1500);
    } else {
      $('keepa-button').innerHTML = 'Reload Keepa data <span>↗</span>';
      state.jobId = null;
    }
  } catch (error) {
    $('keepa-error').textContent = error.message;
    state.pollTimer = setTimeout(pollKeepa, 5000);
  }
}

function keepaNumber(value, divisor = 1) {
  return value == null || value === -1 || value === -2 ? null : Number(value) / divisor;
}

function keepaIdentifier(value) {
  return String(value ?? '').replace(/[^0-9A-Za-z]/g, '');
}

function clientKeepaMetric(product) {
  const stats = product.stats || {};
  const current = stats.current || [];
  const amazonPrice = keepaNumber(current[0], 100);
  const buyBoxPrice = keepaNumber(current[18], 100);
  const offers = product.offers || [];
  const order = product.liveOffersOrder || offers.map((offer, index) => index);
  const sellerOffers = order.filter(index => index < offers.length).map(index => {
    const offer = offers[index];
    const csv = offer.offerCSV || [];
    const stock = offer.stockCSV || [];
    return {
      seller_id: offer.sellerId, is_amazon: Boolean(offer.isAmazon),
      price: csv.length >= 2 ? keepaNumber(csv[csv.length - 2], 100) : null,
      shipping: csv.length >= 1 ? keepaNumber(csv[csv.length - 1], 100) : null,
      quantity: stock.length ? stock[stock.length - 1] : null,
      is_fba: Boolean(offer.isFBA), is_prime: Boolean(offer.isPrime)
    };
  });
  const thirdPartyPrices = sellerOffers.map(offer => !offer.is_amazon && offer.price != null ? offer.price + (offer.shipping || 0) : null).filter(value => value != null);
  const resolvedPrice = amazonPrice == null && thirdPartyPrices.length ? Math.min(...thirdPartyPrices) : (buyBoxPrice || amazonPrice);
  return {
    asin: String(product.asin || ''), ean: product.eanList?.[0] || product.ean || null, upc: product.upcList?.[0] || product.upc || null, amazon_price: resolvedPrice, price_source: amazonPrice == null && thirdPartyPrices.length ? 'third_party' : 'amazon',
    monthly_sold: product.monthlySold || stats.monthlySold, sellers: stats.totalOfferCount > 0 ? stats.totalOfferCount : new Set(sellerOffers.map(offer => offer.seller_id).filter(Boolean)).size || null,
    amazon_seller: sellerOffers.some(offer => offer.is_amazon), offers: sellerOffers, title: product.title,
    url: `https://www.amazon.com/dp/${product.asin}`, updated: true
  };
}

async function clientKeepaBatch(rows, key, requestedIdentifiers = rows.map(rowIdentifier)) {
  const identifiers = [...new Set(requestedIdentifiers.filter(Boolean))];
  if (!identifiers.length) return { matches: 0, metrics: new Map() };
  const params = new URLSearchParams({ key, domain: '1', code: identifiers.join(','), stats: '180', offers: '100', stock: '1', 'only-live-offers': '1', 'code-limit': '1', buybox: '1', history: '0' });
  const response = await fetch(`https://api.keepa.com/product?${params}`);
  const payload = await response.json();
  if (!response.ok || payload.error) {
    const message = payload.error?.message || payload.error || `Keepa HTTP error ${response.status}`;
    const error = new Error(String(message));
    error.rateLimited = response.status === 429 || /token|rate/i.test(String(message));
    throw error;
  }
  const metrics = new Map();
  (payload.products || []).forEach((product, productIndex) => {
    const metric = clientKeepaMetric(product);
    const codes = [...(product.upcList || []), ...(product.eanList || []), product.upc, product.ean].map(keepaIdentifier).filter(Boolean);
    codes.forEach(code => {
      metrics.set(code, metric);
      metrics.set(code.replace(/^0+/, ''), metric);
    });
    if (identifiers.length === 1) metrics.set(identifiers[productIndex], metric);
  });
  const sellerIds = [...new Set([...metrics.values()].flatMap(metric => metric.offers.map(offer => offer.seller_id).filter(Boolean)))].slice(0, 100);
  if (sellerIds.length) {
    try {
      const sellerParams = new URLSearchParams({ key, domain: '1', seller: sellerIds.join(',') });
      const sellerResponse = await fetch(`https://api.keepa.com/seller?${sellerParams}`);
      const sellerPayload = await sellerResponse.json();
      const sellers = sellerPayload.sellers || {};
      metrics.forEach(metric => metric.offers.forEach(offer => { offer.seller_name = offer.is_amazon ? 'Amazon' : (sellers[offer.seller_id]?.sellerName || offer.seller_id || 'Unknown seller'); }));
    } catch (error) {
      metrics.forEach(metric => metric.offers.forEach(offer => { offer.seller_name = offer.is_amazon ? 'Amazon' : (offer.seller_id || 'Unknown seller'); }));
    }
  }
  return { matches: rows.filter(row => metrics.has(rowIdentifier(row))).length, metrics };
}

async function startClientKeepaJob(ids) {
  const key = savedKeepaKey();
  $('keepa-button').disabled = true;
  $('keepa-button').textContent = 'Loading Keepa…';
  $('keepa-error').textContent = '';
  let processed = 0;
  let matched = 0;
  for (let start = 0; start < ids.length; start += 10) {
    const batchIds = ids.slice(start, start + 10);
    const batchRows = state.rows.filter(row => batchIds.includes(row.id));
    let batchResult;
    while (!batchResult) {
      try {
        batchResult = await clientKeepaBatch(batchRows, key);
        state.rows.forEach(row => {
          if (batchIds.includes(row.id)) {
            const metric = batchResult.metrics.get(rowIdentifier(row));
            if (metric) row.keepa = metric;
          }
        });
        matched += batchResult.matches;
        persistCatalog();
        render();
        $('api-state').textContent = `Keepa loading · ${count(processed)} of ${count(ids.length)} queried · ${count(matched)} matched`;
      } catch (error) {
        if (!error.rateLimited) throw error;
        $('api-state').textContent = `Keepa waiting · ${count(matched)} matched · retrying in 60s`;
        $('keepa-error').textContent = 'Keepa tokens are empty. Retrying automatically in 60 seconds.';
        await new Promise(resolve => setTimeout(resolve, 60000));
      }
    }
    const unresolvedRows = batchRows.filter(row => !row.keepa);
    for (const row of unresolvedRows) {
      while (true) {
        try {
          const single = await clientKeepaBatch([row], key, [rowIdentifier(row)]);
          const metric = single.metrics.get(rowIdentifier(row));
          if (metric) {
            row.keepa = metric;
            matched += 1;
            persistCatalog();
            render();
          }
          break;
        } catch (error) {
          if (!error.rateLimited) throw error;
          $('api-state').textContent = `Keepa waiting · ${count(matched)} matched · retrying in 60s`;
          $('keepa-error').textContent = 'Keepa tokens are empty. Retrying automatically in 60 seconds.';
          await new Promise(resolve => setTimeout(resolve, 60000));
        }
      }
    }
    const unmatchedRows = batchRows.filter(row => !row.keepa && alternateRowIdentifier(row));
    if (unmatchedRows.length) {
      while (true) {
        try {
          const fallback = await clientKeepaBatch(unmatchedRows, key, unmatchedRows.map(alternateRowIdentifier));
          state.rows.forEach(row => {
            if (!batchIds.includes(row.id)) return;
            const metric = fallback.metrics.get(alternateRowIdentifier(row));
            if (metric) row.keepa = metric;
          });
          matched += fallback.matches;
          persistCatalog();
          render();
          break;
        } catch (error) {
          if (!error.rateLimited) throw error;
          $('api-state').textContent = `Keepa waiting · ${count(matched)} matched · retrying in 60s`;
          $('keepa-error').textContent = 'Keepa tokens are empty. Retrying automatically in 60 seconds.';
          await new Promise(resolve => setTimeout(resolve, 60000));
        }
      }
    }
    processed += batchIds.length;
    $('api-state').textContent = `Keepa loading · ${count(processed)} of ${count(ids.length)} queried · ${count(matched)} matched`;
  }
  $('api-state').textContent = `${count(matched)} products enriched`;
  $('keepa-error').textContent = '';
  $('keepa-button').disabled = false;
  $('keepa-button').innerHTML = 'Reload Keepa data <span>↗</span>';
}

async function loadKeepa() {
  const ids = filteredRows().filter(row => !row.keepa_excluded).map(row => row.id);
  if (state.jobId) {
    $('api-state').textContent = 'Keepa is already loading this catalog';
    $('keepa-error').textContent = 'Please wait for the current Keepa request to finish.';
    return;
  }
  if (!ids.length) {
    $('keepa-error').textContent = 'No products are selected for Keepa in the current search and filters.';
    return;
  }
  if (!savedKeepaKey()) {
    $('keepa-error').textContent = 'Load your Keepa API key before querying Keepa.';
    openKeyDialog();
    return;
  }
  $('api-state').textContent = `Keepa starting · ${count(ids.length)} products selected`;
  if (!API_AVAILABLE) {
    startClientKeepaJob(ids).catch(error => {
      $('keepa-error').textContent = error.message;
      $('api-state').textContent = 'Keepa request failed';
      $('keepa-button').disabled = false;
      $('keepa-button').innerHTML = 'Load Keepa data <span>↗</span>';
    });
    return;
  }
  startKeepaJob(ids);
}

async function startKeepaJob(ids) {
  $('keepa-button').disabled = true; $('keepa-button').textContent = 'Starting Keepa…'; $('keepa-error').textContent = '';
  try {
    const response = await apiFetch('/api/keepa', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({ids}) });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || 'Keepa request failed');
    state.jobId = payload.job.id;
    state.jobVersion = -1;
    pollKeepa();
  } catch (error) {
    $('keepa-error').textContent = error.message;
    $('api-state').textContent = 'Keepa request failed';
    $('keepa-button').disabled = false;
    $('keepa-button').innerHTML = 'Reload Keepa data <span>↗</span>';
  }
}

function updateKeyButton() {
  $('key-button').textContent = savedKeepaKey() ? 'Edit Keepa API key' : 'Load Keepa API key';
}

function openKeyDialog() {
  const dialog = $('key-dialog');
  $('key-input').value = savedKeepaKey();
  if (typeof dialog.showModal === 'function') dialog.showModal();
  else dialog.setAttribute('open', '');
  $('key-input').focus();
}

$('key-button').addEventListener('click', openKeyDialog);
$('key-form').addEventListener('submit', event => {
  if (event.submitter?.value === 'cancel') {
    $('key-dialog').close();
    return;
  }
  event.preventDefault();
  const key = $('key-input').value.trim();
  if (!key) {
    $('key-input').focus();
    return;
  }
  localStorage.setItem('amazon-buy-trigger-keepa-key', key);
  updateKeyButton();
  $('api-state').textContent = API_AVAILABLE ? 'Keepa key loaded' : 'Keepa key loaded · API backend not connected';
  $('key-dialog').close();
});
updateKeyButton();

function resetApp() {
  if (!window.confirm('This will clear out your Keepa key and loaded data. Do you wish to proceed?')) return;
  localStorage.removeItem('amazon-buy-trigger-keepa-key');
  localStorage.removeItem('amazon-buy-trigger-catalog');
  state.rows = [];
  state.filename = '';
  state.expanded.clear();
  state.profitOverrides = {};
  state.jobId = null;
  if (state.pollTimer) clearTimeout(state.pollTimer);
  state.pollTimer = null;
  $('file-input').value = '';
  $('search-input').value = '';
  $('category-filter').innerHTML = '<option value="">All categories</option>';
  $('brand-filter').innerHTML = '<option value="">All brands</option>';
  $('keepa-button').disabled = true;
  $('keepa-button').innerHTML = 'Load Keepa data <span>↗</span>';
  $('upload-status').textContent = 'No workbook loaded yet';
  $('keepa-error').textContent = '';
  $('api-state').textContent = 'Add a Keepa key to enrich results';
  updateKeyButton();
  render();
}

$('reset-button').addEventListener('click', resetApp);

$('file-input').addEventListener('change', event => event.target.files[0] && upload(event.target.files[0]).catch(error => { $('upload-status').textContent = error.message; $('keepa-error').textContent = error.message; }));
$('results-body').addEventListener('click', event => {
  const excludeButton = event.target.closest('.keepa-exclude-button');
  if (excludeButton) {
    const row = state.rows.find(item => item.id === Number(excludeButton.dataset.keepaExcludeId));
    if (row) {
      row.keepa_excluded = !row.keepa_excluded;
      persistCatalog();
      render();
    }
    return;
  }
  const button = event.target.closest('.expand-button');
  if (!button) return;
  const rowId = Number(button.dataset.rowId);
  state.expanded.has(rowId) ? state.expanded.delete(rowId) : state.expanded.add(rowId);
  render();
});
$('results-body').addEventListener('input', event => { const panel = event.target.closest('.profitability'); if (!panel) return; updateProfitability(Number(panel.dataset.profitRowId), panel); });
$('search-input').addEventListener('input', render); $('category-filter').addEventListener('change', render); $('brand-filter').addEventListener('change', render); $('stock-only').addEventListener('change', render); $('keepa-button').addEventListener('click', loadKeepa); $('clear-button').addEventListener('click', () => { $('search-input').value = ''; render(); });

async function hydrate() {
  if (!API_AVAILABLE) {
    $('api-state').textContent = savedKeepaKey() ? 'Keepa ready in browser mode' : 'Add a Keepa key to enrich results';
    $('keepa-error').textContent = '';
    try {
      const saved = JSON.parse(localStorage.getItem('amazon-buy-trigger-catalog') || 'null');
      if (saved?.rows?.length) setRows(saved.rows, saved.filename || 'Saved workbook');
    } catch (error) {
      localStorage.removeItem('amazon-buy-trigger-catalog');
    }
    return;
  }
  const products = await apiFetch('/api/products').then(response => response.json());
  state.rows = products.rows || [];
  state.filename = products.filename || '';
  if (state.rows.length) {
    $('upload-status').textContent = `${count(products.count)} products loaded`;
    $('keepa-button').disabled = false;
    const categories = [...new Set(state.rows.map(row => row.category).filter(Boolean))].sort();
    $('category-filter').innerHTML = '<option value="">All categories</option>' + categories.map(category => `<option>${escapeHtml(category)}</option>`).join('');
    render();
  }
  const status = await apiFetch('/api/status').then(response => response.json());
  state.keepaConfigured = status.keepa_configured;
  if (!status.keepa_configured) $('api-state').textContent = 'Add a Keepa key to enrich results';
  if (status.job) {
    state.jobId = status.job.id;
    state.jobVersion = -1;
    $('keepa-button').disabled = true;
    pollKeepa();
  } else if (status.pending_ids?.length && savedKeepaKey()) {
    startKeepaJob(status.pending_ids);
  }
}

hydrate().catch(error => { $('keepa-error').textContent = error.message; });
