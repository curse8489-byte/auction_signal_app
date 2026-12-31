/* ==========================================================================
   RedevMapV2 — Dedicated Module for 재개발·재건축 Tab Map & 2-Stage Zoom
   ========================================================================== */

(function (global) {
  'use strict';

  const DEFAULT_CENTER = [37.468, 126.905]; // 서울 금천·관악 (독산·신림 공식 정비구역 밀집 핵심지)
  const DEFAULT_ZOOM = 14; // 500m scale on initial open
  const FOCUS_ZOOM = 16;
  const OVERLAP_DEG_THRESHOLD = 0.00025; // ~25m
  const FETCH_DEBOUNCE_MS = 150;

  const state = {
    initialized: false,
    mode: 'leaflet', // 'leaflet' | 'kakao'
    container: null,
    leafletMap: null,
    canvasRenderer: null,
    baseLayer: null,
    satLayer: null,
    isSatellite: false,
    polygonLayer: null,
    bubbleLayer: null,
    itemLayer: null,

    kakaoMap: null,
    kakaoPolygons: [],
    kakaoOverlays: [],
    kakaoPopupOverlay: null,
    kakaoSdkPromise: null,

    features: [],
    zones: [],
    items: [],
    allProperties: [],
    selectedZoneId: '',
    source: '',
    onlyWithItems: false,
    showNames: true,
    vworldKey: '',
    kakaoMapKey: '',

    parcelCache: new Map(),
    parcelAttempted: new Set(),
    parcelFetchTimer: null,
    parcelInFlight: false,

    debounceTimer: null,
    fetchAbort: null,
    lastBboxKey: '',
    polygonCacheMap: new Map(),
    cachedViewportRegions: [],

    callbacks: {
      onSelectProperty: null,
      onSelectZone: null,
      onFilterByPolygon: null,
      toast: null,
    },
  };

  /* ------------------------------------------------------------------------
     Helpers
     ------------------------------------------------------------------------ */

  function escapeHtml(str) {
    if (str === null || str === undefined) return '';
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function notify(msg, type = 'info') {
    if (typeof state.callbacks.toast === 'function') {
      state.callbacks.toast(msg, type);
    }
  }

  function getKakaoKey() {
    const winKey = typeof global.__KAKAO_MAP_KEY === 'string' ? global.__KAKAO_MAP_KEY.trim() : '';
    return winKey || String(state.kakaoMapKey || '').trim();
  }

  function getVworldKey() {
    const winKey = typeof global.__VWORLD_KEY === 'string' ? global.__VWORLD_KEY.trim() : '';
    return winKey || String(state.vworldKey || '').trim();
  }

  function getSingleTypeWord(propertyType) {
    const raw = String(propertyType || '').trim();
    if (!raw) return '물건';
    if (raw.includes('다세대') || raw.includes('빌라') || raw.includes('연립')) return '다세대';
    if (raw.includes('아파트')) return '아파트';
    if (raw.includes('단독') || raw.includes('다가구') || raw.includes('주택')) return '단독';
    if (raw.includes('오피스텔')) return '오피스텔';
    if (raw.includes('근린') || raw.includes('상가') || raw.includes('점포')) return '근린상가';
    if (raw.includes('사무실') || raw.includes('업무') || raw.includes('지식산업')) return '사무실';
    if (raw.includes('창고')) return '창고';
    if (raw.includes('공장')) return '공장';
    if (raw.includes('임야')) return '임야';
    if (raw.includes('농지') || raw === '전' || raw === '답' || raw.includes('과수원')) return '토지';
    if (raw.includes('토지') || raw.includes('대지') || raw.includes('잡종지')) return '토지';
    return raw.split(/[\s/(]+/)[0].slice(0, 4) || '물건';
  }

  function getCategoryColorInfo(propertyType) {
    const raw = String(propertyType || '');
    if (
      raw.includes('사무실') ||
      raw.includes('상가') ||
      raw.includes('근린') ||
      raw.includes('오피스텔') ||
      raw.includes('업무') ||
      raw.includes('공장') ||
      raw.includes('창고')
    ) {
      return { headCls: 'head-orange', dotCls: 'dot-orange', hex: '#E8832A' };
    }
    if (
      raw.includes('토지') ||
      raw.includes('임야') ||
      raw.includes('농지') ||
      raw === '전' ||
      raw === '답' ||
      raw.includes('과수원') ||
      raw.includes('대지')
    ) {
      return { headCls: 'head-green', dotCls: 'dot-green', hex: '#16A34A' };
    }
    return { headCls: 'head-blue', dotCls: 'dot-blue', hex: '#2F5FD0' };
  }

  function formatCompactPrice(won) {
    const num = Number(won || 0);
    if (!Number.isFinite(num) || num <= 0) return '미정';
    if (num >= 100000000) {
      const eok = Math.round((num / 100000000) * 10) / 10;
      return `${Number.isInteger(eok) ? eok.toFixed(0) : eok.toFixed(1)}억`;
    }
    const man = Math.round(num / 10000);
    return `${man.toLocaleString('ko-KR')}만`;
  }

  function formatCompactPyeong(item) {
    const bldg = Number((item && item.building_area_m2) || 0);
    const land = Number((item && item.land_area_m2) || 0);
    const m2 = bldg > 0 ? bldg : land;
    if (!Number.isFinite(m2) || m2 <= 0) return '';
    const py = Math.round(m2 * 0.3025 * 10) / 10;
    return `${py.toFixed(1)}평`;
  }

  function calcRatioPct(item) {
    const minP = Number((item && item.min_price) || 0);
    const appP = Number((item && item.appraisal_price) || 0);
    if (!Number.isFinite(minP) || !Number.isFinite(appP) || appP <= 0 || minP <= 0) return null;
    return Math.round((minP / appP) * 100);
  }

  function hasValidCoords(item) {
    if (!item) return false;
    const lat = Number(item.lat);
    const lng = Number(item.lng);
    return Number.isFinite(lat) && Number.isFinite(lng) && lat > 32 && lat < 39.5 && lng > 124 && lng < 132;
  }

  function computeFeatureCentroid(feat) {
    const props = (feat && feat.properties) || {};
    if (Array.isArray(props.centroid) && props.centroid.length === 2) {
      const cLat = Number(props.centroid[0]);
      const cLng = Number(props.centroid[1]);
      if (Number.isFinite(cLat) && Number.isFinite(cLng) && cLat > 30 && cLng > 120) {
        return [cLat, cLng];
      }
    }
    const geom = feat && feat.geometry;
    if (!geom || !Array.isArray(geom.coordinates)) return null;
    let ring = null;
    if (geom.type === 'Polygon' && Array.isArray(geom.coordinates[0])) {
      ring = geom.coordinates[0];
    } else if (geom.type === 'MultiPolygon' && Array.isArray(geom.coordinates[0]) && Array.isArray(geom.coordinates[0][0])) {
      ring = geom.coordinates[0][0];
    }
    if (!ring || !ring.length) return null;
    let minLng = Infinity;
    let maxLng = -Infinity;
    let minLat = Infinity;
    let maxLat = -Infinity;
    for (const pt of ring) {
      const lng = Number(pt[0]);
      const lat = Number(pt[1]);
      if (!Number.isFinite(lat) || !Number.isFinite(lng)) continue;
      if (lng < minLng) minLng = lng;
      if (lng > maxLng) maxLng = lng;
      if (lat < minLat) minLat = lat;
      if (lat > maxLat) maxLat = lat;
    }
    if (!Number.isFinite(minLat) || !Number.isFinite(minLng)) return null;
    return [(minLat + maxLat) / 2, (minLng + maxLng) / 2];
  }

  function getFeatureCacheId(feat) {
    if (!feat) return '';
    if (feat.id !== undefined && feat.id !== null && String(feat.id) !== '') {
      return String(feat.id);
    }
    const props = feat.properties || {};
    if (props.id !== undefined && props.id !== null && String(props.id) !== '') {
      return String(props.id);
    }
    if (props.zone_id !== undefined && props.zone_id !== null && String(props.zone_id) !== '') {
      return String(props.zone_id);
    }
    const c = computeFeatureCentroid(feat);
    const name = String(props.name || props.zone_name || '');
    return c ? `${name}_${c[0].toFixed(5)}_${c[1].toFixed(5)}` : name;
  }

  function getFeatureBbox(feat) {
    if (!feat) return null;
    if (feat._cachedBbox) return feat._cachedBbox;
    const geom = feat.geometry;
    if (!geom || !Array.isArray(geom.coordinates)) return null;

    let minLat = Infinity;
    let maxLat = -Infinity;
    let minLng = Infinity;
    let maxLng = -Infinity;

    const scanRing = (ring) => {
      if (!Array.isArray(ring)) return;
      for (const pt of ring) {
        if (!Array.isArray(pt) || pt.length < 2) continue;
        const lng = Number(pt[0]);
        const lat = Number(pt[1]);
        if (!Number.isFinite(lat) || !Number.isFinite(lng)) continue;
        if (lat < minLat) minLat = lat;
        if (lat > maxLat) maxLat = lat;
        if (lng < minLng) minLng = lng;
        if (lng > maxLng) maxLng = lng;
      }
    };

    if (geom.type === 'Polygon') {
      scanRing(geom.coordinates[0]);
    } else if (geom.type === 'MultiPolygon') {
      for (const poly of geom.coordinates) {
        if (Array.isArray(poly)) scanRing(poly[0]);
      }
    }

    if (!Number.isFinite(minLat) || !Number.isFinite(minLng)) return null;
    const bbox = { minLat, maxLat, minLng, maxLng };
    feat._cachedBbox = bbox;
    return bbox;
  }

  function bboxIntersects(a, b) {
    if (!a || !b) return true;
    return !(a.maxLat < b.minLat || a.minLat > b.maxLat || a.maxLng < b.minLng || a.minLng > b.maxLng);
  }

  function getFeaturesIntersectingBounds(bounds) {
    if (!bounds) return [...state.polygonCacheMap.values()];
    const matched = [];
    for (const feat of state.polygonCacheMap.values()) {
      const fBbox = getFeatureBbox(feat);
      if (!fBbox || bboxIntersects(fBbox, bounds)) {
        matched.push(feat);
      }
    }
    return matched;
  }

  function buildBubbleLines(props) {
    const title = String(props.name || props.zone_name || '정비구역').trim();
    const parts = [];
    if (props.project_type) parts.push(String(props.project_type).trim());
    if (props.stage) parts.push(String(props.stage).trim());
    let sub = parts.join(' · ');
    if (!sub) {
      sub = String(props.category || '정비구역').trim();
    }
    return { title, sub };
  }

  function isPolygonSelected(feat) {
    if (!state.selectedZoneId) return false;
    const props = (feat && feat.properties) || {};
    const zId = String(props.zone_id || props.id || feat.id || '');
    if (zId && zId === String(state.selectedZoneId)) return true;
    const selectedZone = (state.zones || []).find((z) => String(z.id) === String(state.selectedZoneId));
    if (selectedZone && selectedZone.name && props.name === selectedZone.name) return true;
    return false;
  }

  function getPolygonPropertyCount(feat) {
    const props = (feat && feat.properties) || {};
    if (typeof props.property_count === 'number') return props.property_count;
    if (props.property_count !== undefined && props.property_count !== null) {
      const n = Number(props.property_count);
      if (Number.isFinite(n)) return n;
    }
    if (Array.isArray(props.property_ids)) return props.property_ids.length;
    return 0;
  }

  function resolveZoneStyleType(feat) {
    const props = (feat && feat.properties) || {};
    const explicit = String(props.zone_style_type || '').trim().toLowerCase();
    if (explicit === 'redev' || explicit === 'reconst' || explicit === 'urban' || explicit === 'district') {
      return explicit;
    }
    const text = `${props.name || ''} ${props.category || ''} ${props.project_type || ''}`;
    if (text.includes('재건축')) return 'reconst';
    if (text.includes('도시개발') || text.includes('개발제한') || props.layer === 'LT_C_UD801') return 'urban';
    if (text.includes('지구단위') || props.layer === 'LT_C_UPISUQ161') return 'district';
    return 'redev';
  }

  function getPolygonStyle(feat, cnt, selected) {
    const emphasized = cnt > 0 || selected;
    if (emphasized) {
      return {
        color: '#2563EB',
        weight: 2.0,
        opacity: 0.95,
        fillColor: '#3B66F5',
        fillOpacity: 0.22,
      };
    }
    return {
      color: '#3B66F5',
      weight: 1.5,
      opacity: 0.9,
      fillColor: '#3B66F5',
      fillOpacity: 0.10,
    };
  }

  function normalizeZoneName(name) {
    return String(name || '').replace(/\s+/g, '').toLowerCase();
  }

  function getZoneValidItems(z) {
    const byId = new Map();
    for (const it of (z && z.items) || []) {
      if (it && it.id != null && hasValidCoords(it)) {
        byId.set(String(it.id), it);
      }
    }
    if (byId.size === 0 && z) {
      const zId = String(z.id || '');
      const zNorm = normalizeZoneName(z.name);
      for (const pool of [state.items || [], state.allProperties || []]) {
        for (const it of pool) {
          if (!it || it.id == null || !hasValidCoords(it)) continue;
          if (state.source && it.source && it.source !== state.source) continue;
          const matchId = zId && String(it.redev_zone_id || '') === zId;
          const matchName = zNorm && it.redev_zone_name && normalizeZoneName(it.redev_zone_name) === zNorm;
          if (matchId || matchName) {
            byId.set(String(it.id), it);
          }
        }
      }
    }
    return [...byId.values()];
  }

  function zoneHasOfficialPolygon(z, zValidItems) {
    const zId = String((z && z.id) || '');
    const zNorm = normalizeZoneName(z && z.name);
    const zIsDistrict = zNorm.includes('지구단위');
    const itemIdSet = new Set((zValidItems || []).map((it) => String(it.id)));

    for (const feat of state.features || []) {
      const props = (feat && feat.properties) || {};
      const fZoneId = String(props.zone_id || '');
      if (zId && fZoneId && fZoneId === zId) return true;
      if (zNorm && props.name && normalizeZoneName(props.name) === zNorm) return true;

      const styleType = resolveZoneStyleType(feat);
      const isCustom = props.source === 'custom_dropbox_boundary';
      if ((isCustom || styleType !== 'district' || zIsDistrict) && itemIdSet.size > 0 && Array.isArray(props.property_ids)) {
        for (const pid of props.property_ids) {
          if (itemIdSet.has(String(pid))) return true;
        }
      }
    }
    return false;
  }

  function getMissingPolygonZones(bounds) {
    const missing = [];
    for (const z of state.zones || []) {
      const isSel = Boolean(state.selectedZoneId && String(z.id) === String(state.selectedZoneId));
      const zValidItems = getZoneValidItems(z);
      const hasItems = Number(z.item_count || 0) > 0 || zValidItems.length > 0;
      if (!isSel && !hasItems) continue;

      let cLat = Number(z && z.lat);
      let cLng = Number(z && z.lng);
      if (zValidItems.length > 0) {
        cLat = zValidItems.reduce((s, it) => s + Number(it.lat), 0) / zValidItems.length;
        cLng = zValidItems.reduce((s, it) => s + Number(it.lng), 0) / zValidItems.length;
      }
      if (!Number.isFinite(cLat) || !Number.isFinite(cLng) || cLat <= 32 || cLng <= 124) continue;
      if (bounds && !bounds.contains(cLat, cLng) && !isSel) continue;
      if (zoneHasOfficialPolygon(z, zValidItems)) continue;

      missing.push({ zone: z, isSel, zValidItems, cLat, cLng });
    }
    return missing;
  }

  function getActivePropertyItems() {
    const byId = new Map();
    const selZone = state.selectedZoneId
      ? (state.zones || []).find((z) => String(z.id) === String(state.selectedZoneId))
      : null;

    if (selZone && Array.isArray(selZone.items) && selZone.items.length > 0) {
      for (const it of selZone.items) {
        if (it && it.id != null && hasValidCoords(it)) {
          byId.set(it.id, it);
        }
      }
      return [...byId.values()];
    }

    for (const it of state.items || []) {
      if (it && it.id != null && hasValidCoords(it)) {
        byId.set(it.id, it);
      }
    }
    for (const z of state.zones || []) {
      for (const it of (z && z.items) || []) {
        if (it && it.id != null && hasValidCoords(it) && !byId.has(it.id)) {
          byId.set(it.id, it);
        }
      }
    }
    const allById = new Map();
    for (const it of state.allProperties || []) {
      if (it && it.id != null) allById.set(it.id, it);
    }
    for (const feat of state.features || []) {
      const p = (feat && feat.properties) || {};
      if (Array.isArray(p.property_ids)) {
        for (const pid of p.property_ids) {
          if (!byId.has(pid) && allById.has(pid)) {
            const cand = allById.get(pid);
            if (hasValidCoords(cand) && (!state.source || cand.source === state.source)) {
              byId.set(pid, cand);
            }
          }
        }
      }
    }

    const merged = [...byId.values()];
    if (!state.selectedZoneId) return merged;

    const selectedZone = (state.zones || []).find((z) => String(z.id) === String(state.selectedZoneId));
    const polyIds = new Set();
    for (const feat of state.features || []) {
      if (isPolygonSelected(feat)) {
        const ids = (feat.properties && feat.properties.property_ids) || [];
        for (const pid of ids) polyIds.add(pid);
      }
    }

    return merged.filter((it) => {
      if (String(it.redev_zone_id || '') === String(state.selectedZoneId)) return true;
      if (selectedZone && selectedZone.name && it.redev_zone_name === selectedZone.name) return true;
      if (polyIds.has(it.id)) return true;
      return false;
    });
  }

  function groupOverlappingItems(items) {
    const groups = [];
    for (const it of items) {
      const lat = Number(it.lat);
      const lng = Number(it.lng);
      let matched = null;
      for (const g of groups) {
        if (Math.abs(g.lat - lat) <= OVERLAP_DEG_THRESHOLD && Math.abs(g.lng - lng) <= OVERLAP_DEG_THRESHOLD) {
          matched = g;
          break;
        }
      }
      if (matched) {
        matched.items.push(it);
      } else {
        groups.push({ lat, lng, items: [it] });
      }
    }
    return groups;
  }

  function buildStage2CardHtml(group) {
    const head = group.items[0];
    const count = group.items.length;
    const typeWord = getSingleTypeWord(head.property_type);
    const { headCls } = getCategoryColorInfo(head.property_type);
    const pyStr = formatCompactPyeong(head);
    const priceStr = formatCompactPrice(head.min_price);
    const ratio = calcRatioPct(head);

    return `
      <div class="redev-v2-card" data-prop-id="${escapeHtml(head.id)}">
        ${count > 1 ? `<span class="redev-v2-overlap-badge">${count}</span>` : ''}
        <div class="redev-v2-card-head ${headCls}">${escapeHtml(typeWord)}</div>
        <div class="redev-v2-card-body">
          ${pyStr ? `<div class="redev-v2-card-area">${escapeHtml(pyStr)}</div>` : ''}
          <div class="redev-v2-card-price">${escapeHtml(priceStr)}</div>
        </div>
        ${ratio !== null ? `<span class="redev-v2-rate-pill">${ratio}%</span>` : ''}
      </div>
    `;
  }

  function buildOverlapPopupElement(group, closePopupFn) {
    const wrap = document.createElement('div');
    wrap.className = 'redev-overlap-popup';

    const header = document.createElement('div');
    header.className = 'redev-overlap-popup-head';
    header.textContent = `동일 위치 물건 ${group.items.length}건`;
    wrap.appendChild(header);

    const list = document.createElement('div');
    list.className = 'redev-overlap-popup-list';

    for (const item of group.items) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'redev-overlap-popup-row';
      const typeWord = getSingleTypeWord(item.property_type);
      const { headCls } = getCategoryColorInfo(item.property_type);
      const pyStr = formatCompactPyeong(item);
      const priceStr = formatCompactPrice(item.min_price);
      const ratio = calcRatioPct(item);
      const addr = String(item.address || item.title || item.case_number || '').slice(0, 34);

      btn.innerHTML = `
        <div class="redev-overlap-row-top">
          <span class="redev-overlap-type ${headCls}">${escapeHtml(typeWord)}</span>
          <strong class="redev-overlap-price">${escapeHtml(priceStr)}</strong>
          ${ratio !== null ? `<span class="redev-overlap-rate">${ratio}%</span>` : ''}
          ${pyStr ? `<span class="redev-overlap-area">${escapeHtml(pyStr)}</span>` : ''}
        </div>
        <div class="redev-overlap-addr">${escapeHtml(addr)}</div>
      `;
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        if (typeof closePopupFn === 'function') closePopupFn();
        if (typeof state.callbacks.onSelectProperty === 'function') {
          state.callbacks.onSelectProperty(item.id);
        }
      });
      list.appendChild(btn);
    }

    wrap.appendChild(list);
    return wrap;
  }

  /* ------------------------------------------------------------------------
     API Fetching (Debounced 150ms + Client Cache + 30% Padded BBox Prefetch)
     ------------------------------------------------------------------------ */

  function getCurrentBounds() {
    if (state.mode === 'kakao' && state.kakaoMap && global.kakao && global.kakao.maps) {
      const b = state.kakaoMap.getBounds();
      const sw = b.getSouthWest();
      const ne = b.getNorthEast();
      return {
        minLat: sw.getLat(),
        minLng: sw.getLng(),
        maxLat: ne.getLat(),
        maxLng: ne.getLng(),
        contains(lat, lng) {
          return lat >= this.minLat && lat <= this.maxLat && lng >= this.minLng && lng <= this.maxLng;
        },
      };
    }
    if (state.leafletMap) {
      const b = state.leafletMap.getBounds();
      return {
        minLat: b.getSouth(),
        minLng: b.getWest(),
        maxLat: b.getNorth(),
        maxLng: b.getEast(),
        contains(lat, lng) {
          return b.contains([lat, lng]);
        },
      };
    }
    return null;
  }

  function getEffectiveZoom() {
    if (state.mode === 'kakao' && state.kakaoMap) {
      // Kakao level 1..14 -> map to Leaflet equivalent: level 7 => z13, level 6 => z14, level 5 => z15, level 4 => z16
      return 20 - state.kakaoMap.getLevel();
    }
    if (state.leafletMap) {
      return state.leafletMap.getZoom();
    }
    return DEFAULT_ZOOM;
  }

  async function fetchPolygonsForViewport(force = false) {
    const bounds = getCurrentBounds();
    if (!bounds) return;

    const zoom = getEffectiveZoom();
    const zoomBucket = zoom <= 13 ? 'coarse' : 'fine';
    const currentSource = state.source || '';

    const isCachedRegion = !force && state.cachedViewportRegions.some((reg) => (
      reg.zoomBucket === zoomBucket &&
      reg.source === currentSource &&
      bounds.minLat >= reg.minLat &&
      bounds.maxLat <= reg.maxLat &&
      bounds.minLng >= reg.minLng &&
      bounds.maxLng <= reg.maxLng
    ));

    if (isCachedRegion) {
      if (state.fetchAbort) {
        try {
          state.fetchAbort.abort();
        } catch {
          // Ignore abort error
        }
        state.fetchAbort = null;
      }
      state.features = getFeaturesIntersectingBounds(bounds);
      render();
      return;
    }

    const latSpan = Math.max(0.001, bounds.maxLat - bounds.minLat);
    const lngSpan = Math.max(0.001, bounds.maxLng - bounds.minLng);
    const padLat = latSpan * 0.30;
    const padLng = lngSpan * 0.30;
    const padded = {
      minLat: bounds.minLat - padLat,
      maxLat: bounds.maxLat + padLat,
      minLng: bounds.minLng - padLng,
      maxLng: bounds.maxLng + padLng,
    };

    const params = new URLSearchParams({
      minLat: padded.minLat.toFixed(5),
      minLng: padded.minLng.toFixed(5),
      maxLat: padded.maxLat.toFixed(5),
      maxLng: padded.maxLng.toFixed(5),
      zoom: String(zoom),
      source: currentSource,
    });
    const bboxKey = params.toString();

    if (state.fetchAbort) {
      try {
        state.fetchAbort.abort();
      } catch {
        // Ignore abort error
      }
    }
    state.fetchAbort = typeof AbortController !== 'undefined' ? new AbortController() : null;
    const signal = state.fetchAbort ? state.fetchAbort.signal : undefined;

    try {
      let resp = await fetch(`/api/redev/polygons?${params.toString()}`, { signal });
      if (resp.status === 404) {
        resp = await fetch(`/api/map/redev-geojson?${params.toString()}`, { signal });
      }
      if (!resp.ok) return;
      const fc = await resp.json();
      if (signal && signal.aborted) return;

      state.lastBboxKey = bboxKey;
      const incoming = Array.isArray(fc && fc.features) ? fc.features : [];
      for (const feat of incoming) {
        const fid = getFeatureCacheId(feat);
        if (fid) {
          state.polygonCacheMap.set(fid, feat);
        }
      }

      state.cachedViewportRegions.push({
        minLat: padded.minLat,
        maxLat: padded.maxLat,
        minLng: padded.minLng,
        maxLng: padded.maxLng,
        zoomBucket,
        source: currentSource,
      });
      if (state.cachedViewportRegions.length > 80) {
        state.cachedViewportRegions.shift();
      }

      const liveBounds = getCurrentBounds() || bounds;
      state.features = getFeaturesIntersectingBounds(liveBounds);
      render();
    } catch (err) {
      if (err && err.name === 'AbortError') return;
      // Ignore transient network errors silently
    }
  }

  function schedulePolygonFetch(force = false) {
    if (state.debounceTimer) {
      clearTimeout(state.debounceTimer);
    }
    state.debounceTimer = setTimeout(() => {
      state.debounceTimer = null;
      fetchPolygonsForViewport(force);
    }, FETCH_DEBOUNCE_MS);
  }

  async function fetchMissingParcelPolygons(missingZones) {
    if (!Array.isArray(missingZones) || missingZones.length === 0) return;
    const neededIds = [];
    for (const mz of missingZones) {
      for (const it of (mz.zValidItems || []).slice(0, 10)) {
        const pidStr = String(it.id);
        if (!state.parcelCache.has(pidStr) && !state.parcelAttempted.has(pidStr)) {
          neededIds.push(pidStr);
        }
      }
    }
    if (neededIds.length === 0 || state.parcelInFlight) return;

    const batch = [...new Set(neededIds)].slice(0, 10);
    for (const pidStr of batch) {
      state.parcelAttempted.add(pidStr);
    }

    state.parcelInFlight = true;
    try {
      const resp = await fetch(`/api/redev/parcels?ids=${encodeURIComponent(batch.join(','))}`);
      if (resp.ok) {
        const fc = await resp.json();
        const feats = Array.isArray(fc && fc.features) ? fc.features : [];
        let updated = false;
        for (const feat of feats) {
          const pProps = (feat && feat.properties) || {};
          if (pProps.property_id != null && feat.geometry) {
            state.parcelCache.set(String(pProps.property_id), feat);
            updated = true;
          }
        }
        if (updated) {
          render();
        }
      }
    } catch {
      // Ignore transient parcel lookup failure silently
    } finally {
      state.parcelInFlight = false;
    }

    // Continue next batch if additional uncached parcel IDs remain
    const remaining = neededIds.filter((pidStr) => !state.parcelAttempted.has(pidStr));
    if (remaining.length > 0) {
      if (state.parcelFetchTimer) clearTimeout(state.parcelFetchTimer);
      state.parcelFetchTimer = setTimeout(() => {
        state.parcelFetchTimer = null;
        fetchMissingParcelPolygons(getMissingPolygonZones(getCurrentBounds()));
      }, 120);
    }
  }

  /* ------------------------------------------------------------------------
     Leaflet Engine (Default + VWorld Base / OSM Fallback)
     ------------------------------------------------------------------------ */

  function buildLeafletLayers(vworldKey) {
    const L = global.L;
    if (!L) return { baseLayer: null, satLayer: null };
    if (vworldKey) {
      const baseLayer = L.tileLayer(
        `https://api.vworld.kr/req/wmts/1.0.0/${encodeURIComponent(vworldKey)}/Base/{z}/{y}/{x}.png`,
        {
          maxZoom: 19,
          minZoom: 6,
          attribution: '&copy; 국토교통부 VWorld',
        }
      );
      const satLayer = L.layerGroup([
        L.tileLayer(
          `https://api.vworld.kr/req/wmts/1.0.0/${encodeURIComponent(vworldKey)}/Satellite/{z}/{y}/{x}.jpeg`,
          { maxZoom: 19, minZoom: 6, attribution: '&copy; 국토교통부 VWorld 위성' }
        ),
        L.tileLayer(
          `https://api.vworld.kr/req/wmts/1.0.0/${encodeURIComponent(vworldKey)}/Hybrid/{z}/{y}/{x}.png`,
          { maxZoom: 19, minZoom: 6 }
        ),
      ]);
      return { baseLayer, satLayer };
    }
    const baseLayer = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 19,
      minZoom: 6,
      attribution: '&copy; OpenStreetMap',
    });
    const satLayer = L.tileLayer(
      'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
      { maxZoom: 19, minZoom: 6, attribution: '&copy; Esri World Imagery' }
    );
    return { baseLayer, satLayer };
  }

  function initLeafletEngine() {
    const L = global.L;
    if (!L || !state.container) return false;
    state.mode = 'leaflet';
    state.container.innerHTML = '';

    const map = L.map(state.container, {
      center: DEFAULT_CENTER,
      zoom: DEFAULT_ZOOM,
      zoomControl: false,
      preferCanvas: true,
    });
    state.canvasRenderer = L.canvas({ padding: 0.5 });

    const layers = buildLeafletLayers(getVworldKey());
    state.baseLayer = layers.baseLayer;
    state.satLayer = layers.satLayer;
    state.isSatellite = false;
    if (state.baseLayer) state.baseLayer.addTo(map);

    L.control.scale({ imperial: false, position: 'bottomleft', maxWidth: 100 }).addTo(map);

    state.polygonLayer = L.layerGroup().addTo(map);
    state.bubbleLayer = L.layerGroup().addTo(map);
    state.itemLayer = L.layerGroup().addTo(map);
    state.leafletMap = map;

    const handleViewChange = () => {
      if (state.polygonCacheMap.size > 0) {
        const b = getCurrentBounds();
        if (b) state.features = getFeaturesIntersectingBounds(b);
      }
      render();
      schedulePolygonFetch(false);
    };
    map.on('moveend', handleViewChange);
    map.on('zoomend', handleViewChange);

    // Trigger initial polygon fetch on map load
    fetchPolygonsForViewport(true);
    return true;
  }

  function formatZoomScaleLabel(zoom) {
    const z = Number(zoom || 13);
    if (z >= 17) return '100m';
    if (z >= 15) return '250m';
    if (z >= 13) return '500m';
    return '1km+';
  }

  function updateStatusChip(zoom, polyCount, itemCount) {
    const chip = document.getElementById('redevStatusChip');
    if (!chip) return;
    const scaleLbl = formatZoomScaleLabel(zoom);
    chip.textContent = `줌 ${zoom}(${scaleLbl}) · 구역선 ${polyCount}개 · 물건 ${itemCount}건`;
  }

  function groupStage1Clusters(items) {
    const threshold = 0.008; // ~800m grouping at 500m wide zoom
    const groups = [];
    for (const it of items) {
      const lat = Number(it.lat);
      const lng = Number(it.lng);
      let placed = false;
      for (const g of groups) {
        if (Math.abs(g.lat - lat) <= threshold && Math.abs(g.lng - lng) <= threshold) {
          g.items.push(it);
          g.lat = g.items.reduce((s, x) => s + Number(x.lat), 0) / g.items.length;
          g.lng = g.items.reduce((s, x) => s + Number(x.lng), 0) / g.items.length;
          placed = true;
          break;
        }
      }
      if (!placed) groups.push({ lat, lng, items: [it] });
    }
    return groups;
  }

  function renderLeaflet() {
    const L = global.L;
    const map = state.leafletMap;
    if (!L || !map) return;

    const zoom = map.getZoom();
    const isStage1 = zoom <= 14;
    const bounds = getCurrentBounds();

    state.polygonLayer.clearLayers();
    state.bubbleLayer.clearLayers();
    state.itemLayer.clearLayers();

    // 1. Render Official VWorld Polygons (+ Stage 1 tooltips OR Stage 2 speech bubbles)
    let drawnPolyCount = 0;
    for (const feat of state.features || []) {
      const props = (feat && feat.properties) || {};
      const cnt = getPolygonPropertyCount(feat);
      const selected = isPolygonSelected(feat);

      if (state.onlyWithItems && cnt === 0 && !selected) {
        continue;
      }

      const style = getPolygonStyle(feat, cnt, selected);

      const poly = L.geoJSON(feat, { style, renderer: state.canvasRenderer }).addTo(state.polygonLayer);
      drawnPolyCount += 1;
      const { title, sub } = buildBubbleLines(props);

      // Stage 1: bind hover tooltip instead of speech bubbles
      if (isStage1 || !state.showNames) {
        const tooltipHtml = `<div class="redev-v2-tt-title">${escapeHtml(title)}${cnt > 0 ? ` <span>(${cnt}건)</span>` : ''}</div><div class="redev-v2-tt-sub">${escapeHtml(sub)}</div>`;
        poly.bindTooltip(tooltipHtml, {
          sticky: true,
          direction: 'top',
          className: 'redev-v2-tooltip',
        });
      }

      poly.on('click', () => handlePolygonClick(feat));

      // Stage 2 (zoom >= 15): white rounded speech bubbles when [✔ 사업명] is checked
      if (!isStage1 && state.showNames) {
        const centroid = computeFeatureCentroid(feat);
        if (centroid && (!bounds || bounds.contains(centroid[0], centroid[1]))) {
          const bubbleIcon = L.divIcon({
            className: 'redev-v2-bubble-wrap',
            html: `
              <div class="redev-v2-bubble ${selected ? 'selected' : ''}">
                <div class="redev-v2-bubble-title">${escapeHtml(title)}</div>
                <div class="redev-v2-bubble-sub">${escapeHtml(sub)}</div>
              </div>
            `,
            iconSize: null,
            iconAnchor: [60, 24],
          });
          const bubbleMarker = L.marker([centroid[0], centroid[1]], {
            icon: bubbleIcon,
            zIndexOffset: selected ? 500 : 300,
          }).addTo(state.bubbleLayer);
          bubbleMarker.on('click', () => handlePolygonClick(feat));
        }
      }
    }

    // 1.5. Real cadastral parcel polygons (LP_PA_CBND_BUBUN) + Stage 2 bubble for zones lacking an official zone polygon
    const missingZones = getMissingPolygonZones(bounds);
    fetchMissingParcelPolygons(missingZones);

    for (const mz of missingZones) {
      const z = mz.zone;
      const isSel = mz.isSel;
      const zValidItems = mz.zValidItems;

      for (const it of zValidItems.slice(0, 10)) {
        const parcelFeat = state.parcelCache.get(String(it.id));
        if (!parcelFeat || !parcelFeat.geometry) continue;
        const pProps = parcelFeat.properties || {};
        const parcelPoly = L.geoJSON(parcelFeat, {
          style: getPolygonStyle(parcelFeat, 1, isSel),
          renderer: state.canvasRenderer,
        }).addTo(state.polygonLayer);
        drawnPolyCount += 1;

        if (isStage1 || !state.showNames) {
          const jibunText = pProps.jibun || pProps.addr || '지적 필지';
          parcelPoly.bindTooltip(
            `<div class="redev-v2-tt-title">${escapeHtml(z.name || '정비구역')} (${zValidItems.length}건)</div><div class="redev-v2-tt-sub">${escapeHtml(jibunText)} · (구역 전체 경계파일 미등록)</div>`,
            { sticky: true, direction: 'top', className: 'redev-v2-tooltip' }
          );
        }
        parcelPoly.on('click', () => {
          if (typeof state.callbacks.onSelectZone === 'function') {
            state.callbacks.onSelectZone(z.id);
          }
        });
      }

      if (!isStage1 && state.showNames) {
        const bIcon = L.divIcon({
          className: 'redev-v2-bubble-wrap',
          html: `
            <div class="redev-v2-bubble ${isSel ? 'selected' : ''}">
              <div class="redev-v2-bubble-title">${escapeHtml(z.name || '정비구역')}</div>
              <div class="redev-v2-bubble-sub">(구역 전체 경계파일 미등록)</div>
            </div>
          `,
          iconSize: null,
          iconAnchor: [70, 26],
        });
        const bMarker = L.marker([mz.cLat, mz.cLng], {
          icon: bIcon,
          zIndexOffset: isSel ? 520 : 320,
        }).addTo(state.bubbleLayer);
        bMarker.on('click', () => {
          if (typeof state.callbacks.onSelectZone === 'function') {
            state.callbacks.onSelectZone(z.id);
          }
        });
      }
    }

    // 2. Render Properties: Stage 1 (Dark-Blue Circular Number Markers, ZERO cards) vs Stage 2 (compact Madang cards)
    const activeItems = getActivePropertyItems();
    const visibleItems = bounds
      ? activeItems.filter((it) => bounds.contains(Number(it.lat), Number(it.lng)))
      : activeItems;

    updateStatusChip(zoom, drawnPolyCount, visibleItems.length);

    if (isStage1) {
      // Stage 1 (zoom <= 14): Prominent dark-blue circular number markers (e.g. 2, 1), ZERO .redev-v2-card
      const clusters = groupStage1Clusters(visibleItems);
      for (const cl of clusters) {
        const count = cl.items.length;
        const numIcon = L.divIcon({
          className: 'redev-v2-count-wrap',
          html: `<div class="redev-v2-count-marker" title="클릭 시 250m로 확대 (${count}건)">${count}</div>`,
          iconSize: [30, 30],
          iconAnchor: [15, 15],
        });
        const cm = L.marker([cl.lat, cl.lng], {
          icon: numIcon,
          zIndexOffset: 720,
        }).addTo(state.itemLayer);
        cm.on('click', () => {
          map.setView([cl.lat, cl.lng], FOCUS_ZOOM, { animate: false });
          render();
          fetchPolygonsForViewport(true);
        });
      }
      return;
    }

    // Stage 2 (zoom >= 15): Compact Madang property cards with 25m overlap grouping
    const groups = groupOverlappingItems(visibleItems);
    const capped = groups.slice(0, 80);
    for (const group of capped) {
      const cardIcon = L.divIcon({
        className: 'redev-v2-card-wrap',
        html: buildStage2CardHtml(group),
        iconSize: null,
        iconAnchor: [36, 44],
      });
      const pm = L.marker([group.lat, group.lng], {
        icon: cardIcon,
        zIndexOffset: group.items.length > 1 ? 850 : 800,
      }).addTo(state.itemLayer);

      if (group.items.length === 1) {
        const single = group.items[0];
        pm.on('click', () => {
          if (typeof state.callbacks.onSelectProperty === 'function') {
            state.callbacks.onSelectProperty(single.id);
          }
        });
      } else {
        pm.on('click', () => {
          const popupEl = buildOverlapPopupElement(group, () => map.closePopup());
          L.popup({ maxWidth: 280, className: 'redev-v2-popup' })
            .setLatLng([group.lat, group.lng])
            .setContent(popupEl)
            .openOn(map);
        });
      }
    }
  }

  /* ------------------------------------------------------------------------
     Kakao Map JS SDK Engine (when window.__KAKAO_MAP_KEY is non-empty)
     ------------------------------------------------------------------------ */

  function showKakaoFallbackBanner() {
    const banner = document.getElementById('redevKakaoFallbackBanner');
    if (!banner) return;
    const origin = (global.location && global.location.origin) ? global.location.origin : 'http://localhost:8765';
    banner.innerHTML = `
      <span>카카오 개발자 콘솔에 [${escapeHtml(origin)}] 도메인을 등록해 주세요 — 무료 VWorld 일반지도로 안전 전환되었습니다.</span>
      <button type="button" class="redev-kakao-fallback-banner-close" aria-label="안내 닫기">&times;</button>
    `;
    const closeBtn = banner.querySelector('.redev-kakao-fallback-banner-close');
    if (closeBtn) {
      closeBtn.addEventListener('click', () => banner.classList.add('hidden'));
    }
    banner.classList.remove('hidden');
  }

  function hideKakaoFallbackBanner() {
    const banner = document.getElementById('redevKakaoFallbackBanner');
    if (banner) {
      banner.classList.add('hidden');
    }
  }

  function loadKakaoSdk(key) {
    if (global.kakao && global.kakao.maps && typeof global.kakao.maps.Map === 'function') {
      return Promise.resolve(true);
    }
    if (state.kakaoSdkPromise) return state.kakaoSdkPromise;

    state.kakaoSdkPromise = new Promise((resolve) => {
      let settled = false;
      const finish = (ok) => {
        if (settled) return;
        settled = true;
        if (!ok) {
          state.kakaoSdkPromise = null;
        }
        resolve(ok);
      };
      const timer = setTimeout(() => finish(false), 4000);

      const onSdkReady = () => {
        if (global.kakao && global.kakao.maps && typeof global.kakao.maps.load === 'function') {
          try {
            global.kakao.maps.load(() => {
              clearTimeout(timer);
              const ready = Boolean(global.kakao && global.kakao.maps && typeof global.kakao.maps.Map === 'function');
              finish(ready);
            });
          } catch {
            clearTimeout(timer);
            finish(false);
          }
        } else if (global.kakao && global.kakao.maps && typeof global.kakao.maps.Map === 'function') {
          clearTimeout(timer);
          finish(true);
        } else {
          clearTimeout(timer);
          finish(false);
        }
      };

      if (global.kakao && global.kakao.maps) {
        onSdkReady();
        return;
      }

      const expectedSrc = `https://dapi.kakao.com/v2/maps/sdk.js?appkey=${encodeURIComponent(key)}&autoload=false`;
      const existing = document.querySelector('script[data-redev-kakao-sdk="1"], script[src*="dapi.kakao.com/v2/maps/sdk.js"]');
      if (existing) {
        if (existing.src && !existing.src.includes(`appkey=${encodeURIComponent(key)}`)) {
          existing.remove();
        } else if (existing.dataset.kakaoStatus === 'error') {
          clearTimeout(timer);
          finish(false);
          return;
        } else if (existing.dataset.kakaoStatus === 'loaded') {
          onSdkReady();
          return;
        } else {
          existing.addEventListener('load', () => {
            existing.dataset.kakaoStatus = 'loaded';
            onSdkReady();
          }, { once: true });
          existing.addEventListener('error', () => {
            existing.dataset.kakaoStatus = 'error';
            clearTimeout(timer);
            finish(false);
          }, { once: true });
          return;
        }
      }

      const script = document.createElement('script');
      script.dataset.redevKakaoSdk = '1';
      script.dataset.kakaoStatus = 'loading';
      script.src = expectedSrc;
      script.async = true;
      script.onload = () => {
        script.dataset.kakaoStatus = 'loaded';
        onSdkReady();
      };
      script.onerror = () => {
        script.dataset.kakaoStatus = 'error';
        clearTimeout(timer);
        finish(false);
      };
      document.head.appendChild(script);
    });

    return state.kakaoSdkPromise;
  }

  function clearKakaoLayers() {
    for (const poly of state.kakaoPolygons) {
      try { poly.setMap(null); } catch {}
    }
    state.kakaoPolygons = [];
    for (const ov of state.kakaoOverlays) {
      try { ov.setMap(null); } catch {}
    }
    state.kakaoOverlays = [];
    if (state.kakaoPopupOverlay) {
      try { state.kakaoPopupOverlay.setMap(null); } catch {}
      state.kakaoPopupOverlay = null;
    }
  }

  function initKakaoEngine() {
    if (!global.kakao || !global.kakao.maps || typeof global.kakao.maps.Map !== 'function' || !state.container) {
      return false;
    }
    const km = global.kakao.maps;
    try {
      state.mode = 'kakao';
      state.container.innerHTML = '';

      const map = new km.Map(state.container, {
        center: new km.LatLng(DEFAULT_CENTER[0], DEFAULT_CENTER[1]),
        level: 20 - DEFAULT_ZOOM, // zoom 14 => level 6 (~500m)
      });
      state.kakaoMap = map;
      state.isSatellite = false;
      hideKakaoFallbackBanner();

      const handleIdle = () => {
        render();
        schedulePolygonFetch(false);
      };
      km.event.addListener(map, 'idle', handleIdle);
      km.event.addListener(map, 'zoom_changed', () => render());

      render();
      fetchPolygonsForViewport(true);
      return true;
    } catch {
      state.kakaoMap = null;
      state.mode = 'leaflet';
      state.container.innerHTML = '';
      return false;
    }
  }

  function renderKakao() {
    const km = global.kakao && global.kakao.maps;
    const map = state.kakaoMap;
    if (!km || !map) return;

    clearKakaoLayers();

    const zoom = getEffectiveZoom();
    const isStage1 = zoom <= 14;
    const bounds = getCurrentBounds();

    const buildRingPath = (ring) => ring.map((pt) => new km.LatLng(Number(pt[1]), Number(pt[0])));

    // 1. Official Polygons + Stage 2 Speech Bubbles
    let drawnPolyCount = 0;
    for (const feat of state.features || []) {
      const props = (feat && feat.properties) || {};
      const cnt = getPolygonPropertyCount(feat);
      const selected = isPolygonSelected(feat);
      if (state.onlyWithItems && cnt === 0 && !selected) continue;

      const geom = feat && feat.geometry;
      if (!geom || !Array.isArray(geom.coordinates)) continue;

      const ringsList = geom.type === 'Polygon'
        ? [geom.coordinates]
        : (geom.type === 'MultiPolygon' ? geom.coordinates : []);
      const polyStyle = getPolygonStyle(feat, cnt, selected);
      let drewAnyRing = false;

      for (const polyCoords of ringsList) {
        if (!Array.isArray(polyCoords) || !polyCoords.length) continue;
        const paths = polyCoords.map(buildRingPath);
        const poly = new km.Polygon({
          map,
          path: paths.length === 1 ? paths[0] : paths,
          strokeWeight: polyStyle.weight,
          strokeColor: polyStyle.color,
          strokeOpacity: polyStyle.opacity,
          fillColor: polyStyle.fillColor,
          fillOpacity: polyStyle.fillOpacity,
        });
        km.event.addListener(poly, 'click', () => handlePolygonClick(feat));
        state.kakaoPolygons.push(poly);
        drewAnyRing = true;
      }
      if (drewAnyRing) {
        drawnPolyCount += 1;
      }

      if (!isStage1 && state.showNames) {
        const centroid = computeFeatureCentroid(feat);
        if (centroid && (!bounds || bounds.contains(centroid[0], centroid[1]))) {
          const { title, sub } = buildBubbleLines(props);
          const el = document.createElement('div');
          el.className = `redev-v2-bubble ${selected ? 'selected' : ''}`;
          el.innerHTML = `
            <div class="redev-v2-bubble-title">${escapeHtml(title)}</div>
            <div class="redev-v2-bubble-sub">${escapeHtml(sub)}</div>
          `;
          el.addEventListener('click', (e) => {
            e.stopPropagation();
            handlePolygonClick(feat);
          });
          const ov = new km.CustomOverlay({
            map,
            position: new km.LatLng(centroid[0], centroid[1]),
            content: el,
            yAnchor: 0.5,
            zIndex: selected ? 500 : 300,
          });
          state.kakaoOverlays.push(ov);
        }
      }
    }

    // 1.5. Real cadastral parcel polygons (LP_PA_CBND_BUBUN) + Stage 2 bubble for zones lacking an official zone polygon
    const missingZones = getMissingPolygonZones(bounds);
    fetchMissingParcelPolygons(missingZones);
    for (const mz of missingZones) {
      const z = mz.zone;
      const isSel = mz.isSel;
      for (const it of mz.zValidItems.slice(0, 10)) {
        const parcelFeat = state.parcelCache.get(String(it.id));
        const pGeom = parcelFeat && parcelFeat.geometry;
        if (!pGeom || !Array.isArray(pGeom.coordinates)) continue;
        const pRingsList = pGeom.type === 'Polygon'
          ? [pGeom.coordinates]
          : (pGeom.type === 'MultiPolygon' ? pGeom.coordinates : []);
        const parcelStyle = getPolygonStyle(parcelFeat, 1, isSel);
        let drewParcel = false;
        for (const polyCoords of pRingsList) {
          if (!Array.isArray(polyCoords) || !polyCoords.length) continue;
          const paths = polyCoords.map(buildRingPath);
          const pPoly = new km.Polygon({
            map,
            path: paths.length === 1 ? paths[0] : paths,
            strokeWeight: parcelStyle.weight,
            strokeColor: parcelStyle.color,
            strokeOpacity: parcelStyle.opacity,
            fillColor: parcelStyle.fillColor,
            fillOpacity: parcelStyle.fillOpacity,
          });
          km.event.addListener(pPoly, 'click', () => {
            if (typeof state.callbacks.onSelectZone === 'function') {
              state.callbacks.onSelectZone(z.id);
            }
          });
          state.kakaoPolygons.push(pPoly);
          drewParcel = true;
        }
        if (drewParcel) {
          drawnPolyCount += 1;
        }
      }
      if (!isStage1 && state.showNames) {
        const el = document.createElement('div');
        el.className = `redev-v2-bubble ${isSel ? 'selected' : ''}`;
        el.innerHTML = `
          <div class="redev-v2-bubble-title">${escapeHtml(z.name || '정비구역')}</div>
          <div class="redev-v2-bubble-sub">(구역 전체 경계파일 미등록)</div>
        `;
        el.addEventListener('click', (e) => {
          e.stopPropagation();
          if (typeof state.callbacks.onSelectZone === 'function') {
            state.callbacks.onSelectZone(z.id);
          }
        });
        const ov = new km.CustomOverlay({
          map,
          position: new km.LatLng(mz.cLat, mz.cLng),
          content: el,
          yAnchor: 0.5,
          zIndex: isSel ? 520 : 320,
        });
        state.kakaoOverlays.push(ov);
      }
    }

    // 2. Properties: Stage 1 (Dark-Blue Circular Number Markers, ZERO cards) vs Stage 2 (compact Madang cards)
    const activeItems = getActivePropertyItems();
    const visibleItems = bounds
      ? activeItems.filter((it) => bounds.contains(Number(it.lat), Number(it.lng)))
      : activeItems;

    updateStatusChip(zoom, drawnPolyCount, visibleItems.length);

    if (isStage1) {
      const clusters = groupStage1Clusters(visibleItems);
      for (const cl of clusters) {
        const count = cl.items.length;
        const markerEl = document.createElement('div');
        markerEl.className = 'redev-v2-count-marker';
        markerEl.title = `클릭 시 250m로 확대 (${count}건)`;
        markerEl.textContent = String(count);
        markerEl.addEventListener('click', (e) => {
          e.stopPropagation();
          map.setLevel(20 - FOCUS_ZOOM, { animate: false });
          map.setCenter(new km.LatLng(cl.lat, cl.lng));
          render();
          fetchPolygonsForViewport(true);
        });
        const ov = new km.CustomOverlay({
          map,
          position: new km.LatLng(cl.lat, cl.lng),
          content: markerEl,
          yAnchor: 0.5,
          zIndex: 720,
        });
        state.kakaoOverlays.push(ov);
      }
      return;
    }

    const groups = groupOverlappingItems(visibleItems);
    for (const group of groups.slice(0, 80)) {
      const wrap = document.createElement('div');
      wrap.innerHTML = buildStage2CardHtml(group);
      const cardEl = wrap.firstElementChild;
      cardEl.addEventListener('click', (e) => {
        e.stopPropagation();
        if (group.items.length === 1) {
          if (typeof state.callbacks.onSelectProperty === 'function') {
            state.callbacks.onSelectProperty(group.items[0].id);
          }
        } else {
          if (state.kakaoPopupOverlay) {
            state.kakaoPopupOverlay.setMap(null);
            state.kakaoPopupOverlay = null;
          }
          const popupBox = document.createElement('div');
          popupBox.className = 'redev-kakao-popup-card';
          const closeBtn = document.createElement('button');
          closeBtn.type = 'button';
          closeBtn.className = 'redev-overlap-popup-close';
          closeBtn.innerHTML = '&times;';
          const closeFn = () => {
            if (state.kakaoPopupOverlay) {
              state.kakaoPopupOverlay.setMap(null);
              state.kakaoPopupOverlay = null;
            }
          };
          closeBtn.addEventListener('click', closeFn);
          popupBox.appendChild(closeBtn);
          popupBox.appendChild(buildOverlapPopupElement(group, closeFn));

          state.kakaoPopupOverlay = new km.CustomOverlay({
            map,
            position: new km.LatLng(group.lat, group.lng),
            content: popupBox,
            yAnchor: 1.15,
            zIndex: 1200,
          });
        }
      });

      const ov = new km.CustomOverlay({
        map,
        position: new km.LatLng(group.lat, group.lng),
        content: cardEl,
        yAnchor: 1.0,
        zIndex: group.items.length > 1 ? 850 : 800,
      });
      state.kakaoOverlays.push(ov);
    }
  }

  /* ------------------------------------------------------------------------
     Shared Interaction & Control Wiring
     ------------------------------------------------------------------------ */

  function handlePolygonClick(feat) {
    const props = (feat && feat.properties) || {};
    const cnt = getPolygonPropertyCount(feat);
    const zoneId = String(props.zone_id || props.id || '');
    const matchingZone = (state.zones || []).find(
      (z) => (zoneId && String(z.id) === zoneId) || (props.name && z.name === props.name)
    );

    if (matchingZone && typeof state.callbacks.onSelectZone === 'function') {
      state.callbacks.onSelectZone(matchingZone.id, props);
    } else if (typeof state.callbacks.onFilterByPolygon === 'function') {
      state.callbacks.onFilterByPolygon(props);
    }
    notify(`${props.name || '정비구역'} (${props.category || '정비구역'}) · 구역 내 매물 ${cnt}건`, 'info');
  }

  function wireControls() {
    const btnLocate = document.getElementById('btnRedevLocate');
    const btnZoomIn = document.getElementById('btnRedevZoomIn');
    const btnZoomOut = document.getElementById('btnRedevZoomOut');
    const btnSat = document.getElementById('btnRedevSatToggle');
    const chkOnly = document.getElementById('redevOnlyWithItemsChk');
    const chkNames = document.getElementById('redevShowNamesChk');

    if (btnZoomIn && !btnZoomIn.dataset.v2Bound) {
      btnZoomIn.dataset.v2Bound = '1';
      btnZoomIn.addEventListener('click', () => {
        if (state.mode === 'kakao' && state.kakaoMap) {
          state.kakaoMap.setLevel(Math.max(1, state.kakaoMap.getLevel() - 1), { animate: true });
        } else if (state.leafletMap) {
          state.leafletMap.zoomIn();
        }
      });
    }

    if (btnZoomOut && !btnZoomOut.dataset.v2Bound) {
      btnZoomOut.dataset.v2Bound = '1';
      btnZoomOut.addEventListener('click', () => {
        if (state.mode === 'kakao' && state.kakaoMap) {
          state.kakaoMap.setLevel(Math.min(14, state.kakaoMap.getLevel() + 1), { animate: true });
        } else if (state.leafletMap) {
          state.leafletMap.zoomOut();
        }
      });
    }

    if (btnLocate && !btnLocate.dataset.v2Bound) {
      btnLocate.dataset.v2Bound = '1';
      btnLocate.addEventListener('click', () => {
        const moveTo = (lat, lng, zoom) => {
          if (state.mode === 'kakao' && state.kakaoMap && global.kakao && global.kakao.maps) {
            state.kakaoMap.setLevel(20 - zoom);
            state.kakaoMap.panTo(new global.kakao.maps.LatLng(lat, lng));
          } else if (state.leafletMap) {
            state.leafletMap.setView([lat, lng], zoom, { animate: true });
          }
        };
        if (navigator.geolocation) {
          navigator.geolocation.getCurrentPosition(
            (pos) => moveTo(pos.coords.latitude, pos.coords.longitude, 15),
            () => moveTo(DEFAULT_CENTER[0], DEFAULT_CENTER[1], DEFAULT_ZOOM),
            { timeout: 3000 }
          );
        } else {
          moveTo(DEFAULT_CENTER[0], DEFAULT_CENTER[1], DEFAULT_ZOOM);
        }
      });
    }

    if (btnSat && !btnSat.dataset.v2Bound) {
      btnSat.dataset.v2Bound = '1';
      btnSat.addEventListener('click', () => {
        state.isSatellite = !state.isSatellite;
        btnSat.classList.toggle('active', state.isSatellite);
        if (state.mode === 'kakao' && state.kakaoMap && global.kakao && global.kakao.maps) {
          state.kakaoMap.setMapTypeId(
            state.isSatellite ? global.kakao.maps.MapTypeId.HYBRID : global.kakao.maps.MapTypeId.ROADMAP
          );
          return;
        }
        if (state.leafletMap && state.satLayer) {
          if (state.isSatellite) {
            if (state.baseLayer) state.leafletMap.removeLayer(state.baseLayer);
            state.satLayer.addTo(state.leafletMap);
          } else {
            state.leafletMap.removeLayer(state.satLayer);
            if (state.baseLayer) state.baseLayer.addTo(state.leafletMap);
          }
        }
      });
    }

    if (chkOnly && !chkOnly.dataset.v2Bound) {
      chkOnly.dataset.v2Bound = '1';
      state.onlyWithItems = Boolean(chkOnly.checked);
      chkOnly.addEventListener('change', () => {
        state.onlyWithItems = Boolean(chkOnly.checked);
        render();
      });
    }

    if (chkNames && !chkNames.dataset.v2Bound) {
      chkNames.dataset.v2Bound = '1';
      state.showNames = Boolean(chkNames.checked);
      chkNames.addEventListener('change', () => {
        state.showNames = Boolean(chkNames.checked);
        render();
      });
    }
  }

  /* ------------------------------------------------------------------------
     Public API
     ------------------------------------------------------------------------ */

  async function init(options = {}) {
    if (options.container) state.container = options.container;
    if (!state.container) state.container = document.getElementById('redevMapCanvas');
    if (typeof options.vworldKey === 'string') state.vworldKey = options.vworldKey;
    if (typeof options.kakaoMapKey === 'string') state.kakaoMapKey = options.kakaoMapKey;
    if (typeof options.onSelectProperty === 'function') state.callbacks.onSelectProperty = options.onSelectProperty;
    if (typeof options.onSelectZone === 'function') state.callbacks.onSelectZone = options.onSelectZone;
    if (typeof options.onFilterByPolygon === 'function') state.callbacks.onFilterByPolygon = options.onFilterByPolygon;
    if (typeof options.toast === 'function') state.callbacks.toast = options.toast;

    wireControls();

    if (state.initialized) {
      invalidateSize();
      return;
    }
    state.initialized = true;

    const kakaoKey = getKakaoKey();
    if (kakaoKey) {
      const ok = await loadKakaoSdk(kakaoKey);
      if (ok && initKakaoEngine()) {
        return;
      }
      showKakaoFallbackBanner();
    } else {
      hideKakaoFallbackBanner();
    }
    initLeafletEngine();
  }

  async function reloadEngine() {
    if (!state.container) state.container = document.getElementById('redevMapCanvas');
    if (state.leafletMap) {
      try { state.leafletMap.remove(); } catch {}
      state.leafletMap = null;
    }
    state.canvasRenderer = null;
    clearKakaoLayers();
    state.kakaoMap = null;
    state.kakaoSdkPromise = null;
    state.initialized = false;
    state.lastBboxKey = '';
    await init();
  }

  function render() {
    if (!state.initialized) return;
    if (state.mode === 'kakao' && state.kakaoMap) {
      renderKakao();
    } else if (state.leafletMap) {
      renderLeaflet();
    }
  }

  function updateData(payload = {}) {
    const prevSource = state.source;
    const prevKakaoKey = getKakaoKey();
    const prevVworldKey = getVworldKey();
    if (Array.isArray(payload.zones)) state.zones = payload.zones;
    if (Array.isArray(payload.items)) state.items = payload.items;
    if (Array.isArray(payload.allProperties)) state.allProperties = payload.allProperties;
    if (payload.selectedZoneId !== undefined) state.selectedZoneId = String(payload.selectedZoneId || '');
    if (payload.source !== undefined) state.source = String(payload.source || '');
    if (payload.onlyWithItems !== undefined) state.onlyWithItems = Boolean(payload.onlyWithItems);
    if (payload.showNames !== undefined) state.showNames = Boolean(payload.showNames);
    if (typeof payload.vworldKey === 'string') state.vworldKey = payload.vworldKey;
    if (typeof payload.kakaoMapKey === 'string') state.kakaoMapKey = payload.kakaoMapKey;

    const nextKakaoKey = getKakaoKey();
    const nextVworldKey = getVworldKey();
    if (state.initialized && (nextKakaoKey !== prevKakaoKey || nextVworldKey !== prevVworldKey)) {
      reloadEngine();
      return;
    }

    if (prevSource !== state.source) {
      state.polygonCacheMap.clear();
      state.cachedViewportRegions = [];
      fetchPolygonsForViewport(true);
    } else {
      render();
    }
  }

  function focusZone(lat, lng, zoneId) {
    if (zoneId !== undefined) {
      state.selectedZoneId = String(zoneId || '');
    }
    let fLat = Number(lat);
    let fLng = Number(lng);

    const selZone = state.selectedZoneId
      ? (state.zones || []).find((z) => String(z.id) === String(state.selectedZoneId))
      : null;
    if (selZone && Array.isArray(selZone.items)) {
      const valid = selZone.items.filter(hasValidCoords);
      if (valid.length > 0) {
        fLat = valid.reduce((s, it) => s + Number(it.lat), 0) / valid.length;
        fLng = valid.reduce((s, it) => s + Number(it.lng), 0) / valid.length;
      }
    }

    if (!Number.isFinite(fLat) || !Number.isFinite(fLng) || fLat <= 32 || fLng <= 124) {
      render();
      return;
    }

    if (state.mode === 'kakao' && state.kakaoMap && global.kakao && global.kakao.maps) {
      state.kakaoMap.setLevel(20 - FOCUS_ZOOM); // level 4 (~250m)
      state.kakaoMap.panTo(new global.kakao.maps.LatLng(fLat, fLng));
      render();
      fetchPolygonsForViewport(true);
      return;
    }

    if (state.leafletMap) {
      state.leafletMap.invalidateSize();
      state.leafletMap.setView([fLat, fLng], FOCUS_ZOOM, { animate: false });
      render();
      fetchPolygonsForViewport(true);
    }
  }

  function invalidateSize() {
    if (state.mode === 'kakao' && state.kakaoMap) {
      try { state.kakaoMap.relayout(); } catch {}
    } else if (state.leafletMap) {
      try { state.leafletMap.invalidateSize(); } catch {}
    }
  }

  function refreshPolygons() {
    fetchPolygonsForViewport(true);
  }

  global.RedevMapV2 = {
    init,
    reloadEngine,
    render,
    updateData,
    focusZone,
    invalidateSize,
    refreshPolygons,
    getEffectiveZoom,
  };
})(window);
