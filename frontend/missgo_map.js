/* ==========================================================================
   Missgo-Style Map Enhancement Module (missgo_map.js)
   - Enhances BOTH full 지도검색 (#mapCanvas) AND detail 위치 미니맵 (#detailMiniMapContainer)
   - Floating Missgo layer pills:
     * 🗺 일반지도 | 🛰 위성지도
     * 📐 연속지적도 (VWorld WMS LP_PA_CBND_BUBUN)
     * 🛣 도시계획도로 (VWorld WMS LT_C_UPISUQ151)
     * 🏛 국유지·도로 소유주체 (GET /api/map/cadastral-ownership GeoJSON polygons)
   - Detail mini-map header controls: 일반 | 위성+지적 | 국유지·도로 + crisp zoom
   ========================================================================== */
(function (global) {
  'use strict';

  const instances = new Set();
  let cachedVworldKey = '';

  function esc(v) {
    return String(v ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function getVworldKey(override) {
    if (override && String(override).trim()) return String(override).trim();
    if (typeof global.__VWORLD_KEY === 'string' && global.__VWORLD_KEY.trim()) {
      return global.__VWORLD_KEY.trim();
    }
    return cachedVworldKey;
  }

  async function ensureVworldKey(override) {
    const existing = getVworldKey(override);
    if (existing) {
      cachedVworldKey = existing;
      return existing;
    }
    try {
      const resp = await fetch('/api/map/config');
      if (resp.ok) {
        const data = await resp.json();
        const k = String((data && data.vworld_key) || '').trim();
        if (k) {
          cachedVworldKey = k;
          global.__VWORLD_KEY = k;
          return k;
        }
      }
    } catch {
      // Ignore network errors
    }
    return '';
  }

  function createBaseLayers(L, vworldKey) {
    if (vworldKey) {
      const baseLayer = L.tileLayer(
        `https://api.vworld.kr/req/wmts/1.0.0/${encodeURIComponent(vworldKey)}/Base/{z}/{y}/{x}.png`,
        { maxZoom: 19, minZoom: 6, attribution: '&copy; 국토교통부 VWorld' }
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
      attribution: '&copy; OpenStreetMap',
    });
    const satLayer = L.tileLayer(
      'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
      { maxZoom: 19, attribution: '&copy; Esri World Imagery' }
    );
    return { baseLayer, satLayer };
  }

  function createVworldWmsLayer(L, layerName, vworldKey, minZoom, zIndex) {
    const domain = (global.location && global.location.hostname) ? global.location.hostname : 'localhost';
    const lowerLayer = String(layerName || '').toLowerCase();
    return L.tileLayer.wms('https://api.vworld.kr/req/wms', {
      service: 'WMS',
      request: 'GetMap',
      version: '1.3.0',
      layers: lowerLayer,
      styles: lowerLayer,
      format: 'image/png',
      transparent: true,
      key: vworldKey,
      domain: domain,
      maxZoom: 20,
      minZoom: minZoom || 13,
      zIndex: zIndex || 350,
      opacity: 0.88,
    });
  }

  function classifyFeatureStyle(props, targetPnu) {
    const p = props || {};
    const cat = String(p.ownership_cat || p.role || p.category || p.parcel_role || p.ownership_category || '').toLowerCase();
    const owner = String(p.posesnSeCodeNm || p.owner_type || p.ownership || p.owner_nm || p.owner || '').trim();
    const jimok = String(p.lndcgrCodeNm || p.jimok || p.lndcgr_code_nm || '').trim();
    const jibun = String(p.jibun || p.addr || p.address || '').trim();
    const pnu = String(p.pnu || '').trim();

    const isSubject = Boolean(
      p.is_subject ||
      cat === 'subject' ||
      cat === 'target' ||
      (targetPnu && pnu && pnu === targetPnu)
    );
    const isPublic = Boolean(
      cat === 'road_public' ||
      cat === 'public_road' ||
      cat === 'state_public' ||
      cat === 'public_land' ||
      p.is_public ||
      p.is_public_owner ||
      /(국유|공유|시유|군유|구유|도유|국가|지방자치|국\(|시·도)/.test(owner)
    );
    const isRoad = Boolean(
      cat === 'road_public' ||
      cat === 'road_private' ||
      cat.includes('road') ||
      p.is_road ||
      p.is_road_jimok ||
      p.is_road_strip_candidate ||
      jimok === '도로' ||
      jimok.includes('도로') ||
      (jibun.endsWith('도') && !jibun.endsWith('수도'))
    );

    if (isSubject) {
      return {
        tag: '본건 필지',
        tagCls: 'ms-tag-subject',
        style: {
          color: '#2563eb',
          weight: 3.2,
          opacity: 0.98,
          fillColor: '#3b82f6',
          fillOpacity: 0.22,
        },
      };
    }
    if (cat === 'road_public' || (isRoad && isPublic)) {
      return {
        tag: '국유지·공유지 도로',
        tagCls: 'ms-tag-pub-road',
        style: {
          color: '#16a34a',
          weight: 2.6,
          opacity: 0.96,
          fillColor: '#16a34a',
          fillOpacity: 0.42,
        },
      };
    }
    if (cat === 'road_private' || (isRoad && !isPublic)) {
      return {
        tag: '사유지 도로 주의',
        tagCls: 'ms-tag-priv-road',
        style: {
          color: '#dc2626',
          weight: 2.6,
          opacity: 0.96,
          fillColor: '#dc2626',
          fillOpacity: 0.42,
        },
      };
    }
    if (cat === 'state_public' || isPublic) {
      return {
        tag: '기타 국·공유지',
        tagCls: 'ms-tag-pub-land',
        style: {
          color: '#0d9488',
          weight: 2.0,
          opacity: 0.9,
          fillColor: '#0d9488',
          fillOpacity: 0.30,
        },
      };
    }
    return {
      tag: '인접 사유지',
      tagCls: 'ms-tag-private',
      style: {
        color: '#64748b',
        weight: 1.3,
        opacity: 0.78,
        fillColor: '#94a3b8',
        fillOpacity: 0.12,
      },
    };
  }

  function normalizeGeoJson(payload) {
    if (!payload || typeof payload !== 'object') return null;
    if (payload.parcels && payload.parcels.type === 'FeatureCollection' && Array.isArray(payload.parcels.features)) {
      return payload.parcels;
    }
    if (payload.type === 'FeatureCollection' && Array.isArray(payload.features)) {
      return payload;
    }
    if (payload.geojson && payload.geojson.type === 'FeatureCollection') {
      return payload.geojson;
    }
    if (payload.data && payload.data.type === 'FeatureCollection') {
      return payload.data;
    }
    if (Array.isArray(payload.features)) {
      return { type: 'FeatureCollection', features: payload.features };
    }
    if (Array.isArray(payload.parcels)) {
      const features = payload.parcels
        .filter((it) => it && it.geometry)
        .map((it) => ({
          type: 'Feature',
          geometry: it.geometry,
          properties: it.properties || it,
        }));
      return { type: 'FeatureCollection', features };
    }
    return null;
  }

  function buildParcelTooltipHtml(props, info) {
    const p = props || {};
    const jibun = p.jibun || p.addr || p.address || p.pnu || '지번 미상';
    const jimok = p.lndcgrCodeNm || p.jimok || p.lndcgr_code_nm || '-';
    const owner = p.posesnSeCodeNm || p.owner_type || p.ownership || p.owner_nm || '소유구분 미확인';
    const rawShare = p.cnrsPsnCo ?? p.co_owner_count ?? p.share_count ?? p.owner_count ?? p.cnrs_psn_co;
    const shareNum = Number(rawShare);
    const shareText = Number.isFinite(shareNum) && shareNum > 0
      ? (shareNum >= 2 ? `<strong style="color:#dc2626;">공유 ${shareNum}명</strong>` : '단독 (1명)')
      : '단독 / 미조회';
    const areaVal = Number(p.area_m2 || p.parea || 0);
    const areaRow = areaVal > 0 ? `<div>면적: <strong>${areaVal.toLocaleString('ko-KR', { maximumFractionDigits: 1 })}㎡</strong></div>` : '';

    return `
      <div class="missgo-parcel-tip">
        <div class="missgo-tip-head">
          <span class="missgo-tip-jibun">${esc(jibun)}</span>
          <span class="missgo-tip-tag ${info.tagCls}">${esc(info.tag)}</span>
        </div>
        <div class="missgo-tip-body">
          <div>지목: <strong>${esc(jimok)}</strong></div>
          <div>소유구분: <strong>${esc(owner)}</strong></div>
          <div>공유인수: ${shareText}</div>
          ${areaRow}
        </div>
      </div>
    `;
  }

  function attachToMap(map, options) {
    const L = global.L;
    if (!L || !map) return null;

    const opts = options || {};
    const mode = opts.mode === 'mini' ? 'mini' : 'full';
    const container = opts.container || (typeof map.getContainer === 'function' ? map.getContainer() : null);
    const toast = typeof opts.toast === 'function' ? opts.toast : null;
    let vworldKey = getVworldKey(opts.vworldKey);

    let baseLayer = opts.baseLayer || null;
    let satLayer = opts.satLayer || null;
    if (!baseLayer || !satLayer) {
      const created = createBaseLayers(L, vworldKey);
      if (!baseLayer) {
        baseLayer = created.baseLayer;
        baseLayer.addTo(map);
      }
      if (!satLayer) {
        satLayer = created.satLayer;
      }
    }

    const ctrlState = {
      baseMode: 'normal', // 'normal' | 'satellite'
      cadastralOn: false,
      urbanRoadOn: false,
      ownershipOn: false,
      ownershipLoading: false,
      miniMode: 'normal', // 'normal' | 'sat_cadastral' | 'ownership'
      cadastralLayer: null,
      urbanRoadLayer: null,
      ownershipLayer: null,
      destroyed: false,
      fetchSeq: 0,
      moveTimer: null,
    };

    let zoomCtrl = null;
    if (mode === 'mini') {
      try {
        zoomCtrl = L.control.zoom({ position: 'bottomright' }).addTo(map);
      } catch {
        // Ignore if zoom control already present
      }
    }

    let uiBar = null;
    let legendEl = null;

    function rebuildTileLayersIfNeeded(newKey) {
      if (!newKey || newKey === vworldKey) return;
      vworldKey = newKey;
      const wasSat = ctrlState.baseMode === 'satellite';
      if (baseLayer && map.hasLayer(baseLayer)) map.removeLayer(baseLayer);
      if (satLayer && map.hasLayer(satLayer)) map.removeLayer(satLayer);
      const created = createBaseLayers(L, vworldKey);
      baseLayer = created.baseLayer;
      satLayer = created.satLayer;
      if (wasSat) satLayer.addTo(map);
      else baseLayer.addTo(map);

      if (ctrlState.cadastralOn) {
        if (ctrlState.cadastralLayer && map.hasLayer(ctrlState.cadastralLayer)) {
          map.removeLayer(ctrlState.cadastralLayer);
        }
        ctrlState.cadastralLayer = createVworldWmsLayer(L, 'LP_PA_CBND_BUBUN', vworldKey, 13, 350).addTo(map);
      }
      if (ctrlState.urbanRoadOn) {
        if (ctrlState.urbanRoadLayer && map.hasLayer(ctrlState.urbanRoadLayer)) {
          map.removeLayer(ctrlState.urbanRoadLayer);
        }
        ctrlState.urbanRoadLayer = createVworldWmsLayer(L, 'LT_C_UPISUQ151', vworldKey, 12, 360).addTo(map);
      }
    }

    function setBaseMode(nextBase) {
      const target = nextBase === 'satellite' ? 'satellite' : 'normal';
      ctrlState.baseMode = target;
      if (target === 'satellite') {
        if (baseLayer && map.hasLayer(baseLayer)) map.removeLayer(baseLayer);
        if (satLayer && !map.hasLayer(satLayer)) satLayer.addTo(map);
      } else {
        if (satLayer && map.hasLayer(satLayer)) map.removeLayer(satLayer);
        if (baseLayer && !map.hasLayer(baseLayer)) baseLayer.addTo(map);
      }
      // Keep overlays above base tiles
      if (ctrlState.cadastralOn && ctrlState.cadastralLayer && typeof ctrlState.cadastralLayer.bringToFront === 'function') {
        ctrlState.cadastralLayer.bringToFront();
      }
      if (ctrlState.urbanRoadOn && ctrlState.urbanRoadLayer && typeof ctrlState.urbanRoadLayer.bringToFront === 'function') {
        ctrlState.urbanRoadLayer.bringToFront();
      }
      updateUI();
    }

    async function setCadastral(enable) {
      ctrlState.cadastralOn = Boolean(enable);
      if (!ctrlState.cadastralOn) {
        if (ctrlState.cadastralLayer && map.hasLayer(ctrlState.cadastralLayer)) {
          map.removeLayer(ctrlState.cadastralLayer);
        }
        updateUI();
        return;
      }
      const key = await ensureVworldKey(vworldKey);
      if (ctrlState.destroyed || !ctrlState.cadastralOn) return;
      if (!key) {
        ctrlState.cadastralOn = false;
        if (toast) toast('연속지적도(VWorld WMS)를 표시하려면 [수집·설정 → 무료 API 설정]에서 브이월드 키를 등록하세요.', 'warning');
        updateUI();
        return;
      }
      vworldKey = key;
      if (ctrlState.cadastralLayer && map.hasLayer(ctrlState.cadastralLayer)) {
        map.removeLayer(ctrlState.cadastralLayer);
      }
      ctrlState.cadastralLayer = createVworldWmsLayer(L, 'LP_PA_CBND_BUBUN', key, 13, 350).addTo(map);
      if (typeof map.getZoom === 'function' && map.getZoom() < 15) {
        if (mode === 'mini') {
          map.setZoom(16);
        } else if (toast) {
          toast('연속지적도 지번·경계선은 지도를 확대(줌 15 이상)하면 선명하게 표시됩니다.', 'info');
        }
      }
      updateUI();
    }

    async function setUrbanRoad(enable) {
      ctrlState.urbanRoadOn = Boolean(enable);
      if (!ctrlState.urbanRoadOn) {
        if (ctrlState.urbanRoadLayer && map.hasLayer(ctrlState.urbanRoadLayer)) {
          map.removeLayer(ctrlState.urbanRoadLayer);
        }
        updateUI();
        return;
      }
      const key = await ensureVworldKey(vworldKey);
      if (ctrlState.destroyed || !ctrlState.urbanRoadOn) return;
      if (!key) {
        ctrlState.urbanRoadOn = false;
        if (toast) toast('도시계획도로(VWorld WMS)를 표시하려면 브이월드 API 키가 필요합니다.', 'warning');
        updateUI();
        return;
      }
      vworldKey = key;
      if (ctrlState.urbanRoadLayer && map.hasLayer(ctrlState.urbanRoadLayer)) {
        map.removeLayer(ctrlState.urbanRoadLayer);
      }
      ctrlState.urbanRoadLayer = createVworldWmsLayer(L, 'LT_C_UPISUQ151', key, 12, 360).addTo(map);
      if (typeof map.getZoom === 'function' && map.getZoom() < 14 && mode === 'full' && toast) {
        toast('도시계획도로 레이어를 켰습니다. 관심 지역을 확대하면 도로 노선이 표시됩니다.', 'info');
      }
      updateUI();
    }

    async function fetchAndRenderOwnership() {
      if (!ctrlState.ownershipOn || ctrlState.destroyed) return;
      const center = (mode === 'mini' && Number.isFinite(Number(opts.lat)) && Number.isFinite(Number(opts.lng)))
        ? { lat: Number(opts.lat), lng: Number(opts.lng) }
        : map.getCenter();
      if (!center || !Number.isFinite(center.lat) || !Number.isFinite(center.lng)) return;

      const seq = ++ctrlState.fetchSeq;
      ctrlState.ownershipLoading = true;
      updateUI();

      try {
        const qs = new URLSearchParams({
          lat: center.lat.toFixed(6),
          lng: center.lng.toFixed(6),
        });
        if (opts.pnu) qs.set('pnu', String(opts.pnu));
        if (opts.propId) qs.set('prop_id', String(opts.propId));

        const resp = await fetch(`/api/map/cadastral-ownership?${qs.toString()}`);
        if (ctrlState.destroyed || seq !== ctrlState.fetchSeq || !ctrlState.ownershipOn) return;
        if (!resp.ok) {
          throw new Error(`HTTP ${resp.status}`);
        }
        const payload = await resp.json();
        const fc = normalizeGeoJson(payload);

        if (ctrlState.ownershipLayer && map.hasLayer(ctrlState.ownershipLayer)) {
          map.removeLayer(ctrlState.ownershipLayer);
          ctrlState.ownershipLayer = null;
        }

        if (!fc || !Array.isArray(fc.features) || fc.features.length === 0) {
          if (toast && payload && (payload.message || payload.error || payload.reason)) {
            toast(payload.message || payload.error || payload.reason, 'info');
          }
          return;
        }

        const targetPnu = String(
          opts.pnu ||
          (payload && payload.summary && payload.summary.subject_pnu) ||
          (payload && payload.subject_pnu) ||
          ''
        ).trim();
        const group = L.layerGroup();
        const parcelLayer = L.geoJSON(fc, {
          style: (feature) => classifyFeatureStyle(feature && feature.properties, targetPnu).style,
          onEachFeature: (feature, layer) => {
            const props = (feature && feature.properties) || {};
            const info = classifyFeatureStyle(props, targetPnu);
            const html = buildParcelTooltipHtml(props, info);
            layer.bindTooltip(html, { sticky: true, direction: 'top', className: 'missgo-leaflet-tip' });
            layer.bindPopup(html, { maxWidth: 260 });
            layer.on('mouseover', () => {
              layer.setStyle({ weight: (info.style.weight || 2) + 1.2, fillOpacity: Math.min(0.65, (info.style.fillOpacity || 0.25) + 0.16) });
            });
            layer.on('mouseout', () => {
              parcelLayer.resetStyle(layer);
            });
          },
        });
        parcelLayer.addTo(group);

        if (payload && payload.urban_roads && payload.urban_roads.type === 'FeatureCollection' && Array.isArray(payload.urban_roads.features) && payload.urban_roads.features.length) {
          const uroadLayer = L.geoJSON(payload.urban_roads, {
            style: () => ({
              color: '#ea580c',
              weight: 2.2,
              dashArray: '5, 4',
              opacity: 0.9,
              fillColor: '#fb923c',
              fillOpacity: 0.16,
            }),
            onEachFeature: (feature, layer) => {
              const up = (feature && feature.properties) || {};
              const uname = up.dgm_nm || up.label || up.road_nm || '도시계획도로';
              layer.bindTooltip(`🛣 도시계획도로: <strong>${esc(uname)}</strong>`, { sticky: true, direction: 'top' });
            },
          });
          uroadLayer.addTo(group);
        }

        ctrlState.ownershipLayer = group.addTo(map);
      } catch (err) {
        if (toast && !ctrlState.destroyed && seq === ctrlState.fetchSeq) {
          toast(`국유지·도로 소유주체 레이어 조회 대기 중 (${err.message || '오류'})`, 'warning');
        }
      } finally {
        if (seq === ctrlState.fetchSeq) {
          ctrlState.ownershipLoading = false;
          updateUI();
        }
      }
    }

    async function setOwnership(enable) {
      ctrlState.ownershipOn = Boolean(enable);
      if (!ctrlState.ownershipOn) {
        if (ctrlState.ownershipLayer && map.hasLayer(ctrlState.ownershipLayer)) {
          map.removeLayer(ctrlState.ownershipLayer);
          ctrlState.ownershipLayer = null;
        }
        ctrlState.ownershipLoading = false;
        updateUI();
        return;
      }
      if (mode === 'mini' && typeof map.getZoom === 'function' && map.getZoom() < 16) {
        map.setZoom(17);
      } else if (mode === 'full' && typeof map.getZoom === 'function' && map.getZoom() < 14 && toast) {
        toast('현재 화면 중심의 국유지·도로 소유주체를 조회합니다. 원하는 지역을 확대하면 더 정밀합니다.', 'info');
      }
      await fetchAndRenderOwnership();
    }

    async function setMiniMode(nextMode) {
      ctrlState.miniMode = nextMode;
      if (nextMode === 'normal') {
        setBaseMode('normal');
        await setCadastral(false);
        await setUrbanRoad(false);
        await setOwnership(false);
      } else if (nextMode === 'sat_cadastral') {
        setBaseMode('satellite');
        await setOwnership(false);
        await setUrbanRoad(false);
        if (typeof map.getZoom === 'function' && map.getZoom() < 16) map.setZoom(16);
        await setCadastral(true);
      } else if (nextMode === 'ownership') {
        setBaseMode('satellite');
        if (typeof map.getZoom === 'function' && map.getZoom() < 16) map.setZoom(17);
        await setCadastral(true);
        await setUrbanRoad(true);
        await setOwnership(true);
      }
      updateUI();
    }

    function onMapMoveEnd() {
      if (mode !== 'full' || !ctrlState.ownershipOn || ctrlState.destroyed) return;
      if (typeof map.getZoom === 'function' && map.getZoom() < 13) return;
      if (ctrlState.moveTimer) clearTimeout(ctrlState.moveTimer);
      ctrlState.moveTimer = setTimeout(() => {
        fetchAndRenderOwnership();
      }, 450);
    }

    map.on('moveend', onMapMoveEnd);

    // Mount UI controls
    function mountControls() {
      if (mode === 'full' && container) {
        const host = container.parentElement || container;
        // Remove any previous layer bar on the same host
        host.querySelectorAll('.missgo-layer-bar, .missgo-legend-card').forEach((n) => n.remove());

        uiBar = document.createElement('div');
        uiBar.className = 'missgo-layer-bar';
        uiBar.setAttribute('role', 'toolbar');
        uiBar.setAttribute('aria-label', '미스고 지도 레이어 제어');
        uiBar.innerHTML = `
          <div class="missgo-base-seg">
            <button type="button" class="missgo-layer-pill is-seg active" data-ms-base="normal">🗺 일반지도</button>
            <button type="button" class="missgo-layer-pill is-seg" data-ms-base="satellite">🛰 위성지도</button>
          </div>
          <span class="missgo-bar-sep" aria-hidden="true"></span>
          <button type="button" class="missgo-layer-pill" data-ms-toggle="cadastral" aria-pressed="false">📐 연속지적도</button>
          <button type="button" class="missgo-layer-pill" data-ms-toggle="urbanRoad" aria-pressed="false">🛣 도시계획도로</button>
          <button type="button" class="missgo-layer-pill" data-ms-toggle="ownership" aria-pressed="false">🏛 국유지·도로 소유주체</button>
        `;
        host.appendChild(uiBar);

        legendEl = document.createElement('div');
        legendEl.className = 'missgo-legend-card hidden';
        legendEl.innerHTML = `
          <span class="ms-leg-item"><i style="background:#3b82f6;border-color:#2563eb;"></i>본건</span>
          <span class="ms-leg-item"><i style="background:#16a34a;border-color:#15803d;"></i>국·공유 도로</span>
          <span class="ms-leg-item"><i style="background:#dc2626;border-color:#b91c1c;"></i>사유지 도로 주의</span>
          <span class="ms-leg-item"><i style="background:#0d9488;border-color:#0f766e;"></i>국·공유지</span>
        `;
        host.appendChild(legendEl);

        if (L.DomEvent) {
          L.DomEvent.disableClickPropagation(uiBar);
          L.DomEvent.disableScrollPropagation(uiBar);
          L.DomEvent.disableClickPropagation(legendEl);
        }

        uiBar.querySelectorAll('[data-ms-base]').forEach((btn) => {
          btn.addEventListener('click', () => setBaseMode(btn.dataset.msBase));
        });
        uiBar.querySelector('[data-ms-toggle="cadastral"]')?.addEventListener('click', () => {
          setCadastral(!ctrlState.cadastralOn);
        });
        uiBar.querySelector('[data-ms-toggle="urbanRoad"]')?.addEventListener('click', () => {
          setUrbanRoad(!ctrlState.urbanRoadOn);
        });
        uiBar.querySelector('[data-ms-toggle="ownership"]')?.addEventListener('click', () => {
          setOwnership(!ctrlState.ownershipOn);
        });
      } else if (mode === 'mini') {
        const hdrHost = opts.headerControlsEl || null;
        if (hdrHost) {
          hdrHost.innerHTML = `
            <div class="mini-map-mode-group" role="group" aria-label="미니맵 모드 전환">
              <button type="button" class="mini-map-mode-btn active" data-mini-mode="normal">일반</button>
              <button type="button" class="mini-map-mode-btn" data-mini-mode="sat_cadastral">위성+지적</button>
              <button type="button" class="mini-map-mode-btn" data-mini-mode="ownership">국유지·도로</button>
            </div>
          `;
          uiBar = hdrHost;
          hdrHost.querySelectorAll('[data-mini-mode]').forEach((btn) => {
            btn.addEventListener('click', () => setMiniMode(btn.dataset.miniMode));
          });
        }
        if (container) {
          container.querySelectorAll('.missgo-legend-card').forEach((n) => n.remove());
          legendEl = document.createElement('div');
          legendEl.className = 'missgo-legend-card is-mini hidden';
          legendEl.innerHTML = `
            <span class="ms-leg-item"><i style="background:#3b82f6;border-color:#2563eb;"></i>본건</span>
            <span class="ms-leg-item"><i style="background:#16a34a;border-color:#15803d;"></i>국·공유 도로</span>
            <span class="ms-leg-item"><i style="background:#dc2626;border-color:#b91c1c;"></i>사유 도로</span>
            <span class="ms-leg-item"><i style="background:#0d9488;border-color:#0f766e;"></i>국·공유지</span>
          `;
          container.appendChild(legendEl);
          if (L.DomEvent) L.DomEvent.disableClickPropagation(legendEl);
        }
      }
    }

    function updateUI() {
      if (mode === 'full' && uiBar) {
        uiBar.querySelectorAll('[data-ms-base]').forEach((btn) => {
          btn.classList.toggle('active', btn.dataset.msBase === ctrlState.baseMode);
        });
        const cadBtn = uiBar.querySelector('[data-ms-toggle="cadastral"]');
        if (cadBtn) {
          cadBtn.classList.toggle('active', ctrlState.cadastralOn);
          cadBtn.setAttribute('aria-pressed', String(ctrlState.cadastralOn));
        }
        const roadBtn = uiBar.querySelector('[data-ms-toggle="urbanRoad"]');
        if (roadBtn) {
          roadBtn.classList.toggle('active', ctrlState.urbanRoadOn);
          roadBtn.setAttribute('aria-pressed', String(ctrlState.urbanRoadOn));
        }
        const ownBtn = uiBar.querySelector('[data-ms-toggle="ownership"]');
        if (ownBtn) {
          ownBtn.classList.toggle('active', ctrlState.ownershipOn);
          ownBtn.classList.toggle('is-loading', ctrlState.ownershipLoading);
          ownBtn.setAttribute('aria-pressed', String(ctrlState.ownershipOn));
          ownBtn.textContent = ctrlState.ownershipLoading ? '🏛 소유주체 조회중...' : '🏛 국유지·도로 소유주체';
        }
      } else if (mode === 'mini' && uiBar) {
        uiBar.querySelectorAll('[data-mini-mode]').forEach((btn) => {
          const isAct = btn.dataset.miniMode === ctrlState.miniMode;
          btn.classList.toggle('active', isAct);
          if (btn.dataset.miniMode === 'ownership') {
            btn.textContent = ctrlState.ownershipLoading ? '조회중...' : '국유지·도로';
          }
        });
      }
      if (legendEl) {
        legendEl.classList.toggle('hidden', !ctrlState.ownershipOn);
      }
    }

    function destroy() {
      ctrlState.destroyed = true;
      if (ctrlState.moveTimer) clearTimeout(ctrlState.moveTimer);
      try { map.off('moveend', onMapMoveEnd); } catch { /* noop */ }
      if (zoomCtrl) {
        try { map.removeControl(zoomCtrl); } catch { /* noop */ }
      }
      if (mode === 'full' && uiBar && uiBar.parentNode) uiBar.remove();
      if (legendEl && legendEl.parentNode) legendEl.remove();
      instances.delete(controller);
    }

    const controller = {
      setBaseMode,
      setCadastral,
      setUrbanRoad,
      setOwnership,
      setMiniMode,
      refreshVworldKey: rebuildTileLayersIfNeeded,
      destroy,
    };

    mountControls();
    updateUI();
    instances.add(controller);
    return controller;
  }

  function setVworldKey(key) {
    const k = String(key || '').trim();
    cachedVworldKey = k;
    global.__VWORLD_KEY = k;
    instances.forEach((inst) => {
      if (inst && typeof inst.refreshVworldKey === 'function') {
        inst.refreshVworldKey(k);
      }
    });
  }

  global.MissgoMapExt = {
    attachToMap,
    setVworldKey,
    getVworldKey,
  };
})(window);
