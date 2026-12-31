/**
 * photo_viewer_enhancer.js
 * Frontend helper module for analyzed photo galleries:
 * - Fetches /api/properties/:id/photos-analyzed
 * - Renders clean caption + resolution pills
 * - Renders toggle button for other-symbol photos inside multi-property appraisal PDFs
 */
(function (global) {
  'use strict';

  const STYLE_ID = 'photo-viewer-enhancer-styles';
  const preloadedUrls = new Set();

  function escapeHtml(str) {
    return String(str == null ? '' : str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function ensureStyles() {
    if (typeof document === 'undefined' || !document.head) return;
    if (document.getElementById(STYLE_ID)) return;

    const style = document.createElement('style');
    style.id = STYLE_ID;
    style.textContent = `
      .pve-caption-pill {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        padding: 4px 12px;
        border-radius: 999px;
        background: rgba(15, 23, 42, 0.82);
        color: #f8fafc;
        font-size: 12px;
        font-weight: 600;
        line-height: 1.35;
        letter-spacing: -0.01em;
        backdrop-filter: blur(6px);
        box-shadow: 0 2px 10px rgba(15, 23, 42, 0.22);
        max-width: 100%;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
      }
      .pve-caption-pill.is-site {
        background: rgba(15, 23, 42, 0.86);
        border: 1px solid rgba(56, 189, 248, 0.35);
      }
      .pve-caption-pill.is-map {
        background: rgba(30, 58, 138, 0.88);
        border: 1px solid rgba(147, 197, 253, 0.38);
      }
      .pve-caption-pill.is-ref {
        background: rgba(51, 65, 85, 0.86);
        border: 1px solid rgba(148, 163, 184, 0.35);
      }
      .pve-caption-cat {
        display: inline-block;
        padding: 1px 7px;
        border-radius: 999px;
        font-size: 10.5px;
        font-weight: 800;
        background: rgba(255, 255, 255, 0.16);
        color: #ffffff;
        flex-shrink: 0;
      }
      .pve-caption-text {
        overflow: hidden;
        text-overflow: ellipsis;
      }
      .pve-caption-res {
        color: #cbd5e1;
        font-variant-numeric: tabular-nums;
        font-size: 11px;
        font-weight: 500;
        flex-shrink: 0;
      }
      .pve-other-symbol-btn {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        padding: 6px 12px;
        border-radius: 999px;
        border: 1px solid #cbd5e1;
        background: #f8fafc;
        color: #334155;
        font-size: 12px;
        font-weight: 700;
        cursor: pointer;
        transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;
        white-space: nowrap;
      }
      .pve-other-symbol-btn:hover {
        background: #eff6ff;
        border-color: #93c5fd;
        color: #1d4ed8;
      }
      .pve-other-symbol-btn.is-expanded {
        background: #1e40af;
        border-color: #1e40af;
        color: #ffffff;
      }
      .pve-cat-tabs {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        flex-wrap: wrap;
      }
      .pve-cat-tab {
        display: inline-flex;
        align-items: center;
        gap: 5px;
        padding: 5px 12px;
        border-radius: 999px;
        border: 1px solid rgba(148, 163, 184, 0.35);
        background: rgba(15, 23, 42, 0.65);
        color: #cbd5e1;
        font-size: 12px;
        font-weight: 700;
        line-height: 1.2;
        cursor: pointer;
        transition: background 0.14s ease, border-color 0.14s ease, color 0.14s ease;
        white-space: nowrap;
      }
      .pve-cat-tab:hover:not(:disabled) {
        background: rgba(30, 41, 59, 0.9);
        border-color: rgba(148, 163, 184, 0.65);
        color: #ffffff;
      }
      .pve-cat-tab.is-active {
        background: #2563eb;
        border-color: #3b82f6;
        color: #ffffff;
        box-shadow: 0 2px 8px rgba(37, 99, 235, 0.35);
      }
      .pve-cat-tab:disabled {
        opacity: 0.45;
        cursor: not-allowed;
      }
    `;
    document.head.appendChild(style);
  }

  /**
   * Fetch analyzed, deduplicated gallery metadata for a property.
   * @param {number|string} propId
   * @param {boolean} [forceRefresh=false]
   * @returns {Promise<Object>}
   */
  async function fetchAnalyzedGallery(propId, forceRefresh) {
    if (propId === undefined || propId === null || propId === '') {
      throw new Error('유효한 물건 ID가 필요합니다.');
    }
    const qs = forceRefresh ? '?force_refresh=true' : '';
    const url = '/api/properties/' + encodeURIComponent(String(propId)) + '/photos-analyzed' + qs;
    const res = await fetch(url, {
      method: 'GET',
      headers: { Accept: 'application/json' },
    });
    if (!res.ok) {
      let detail = '분석 사진 목록을 불러오지 못했습니다.';
      try {
        const body = await res.json();
        if (body && body.detail) detail = String(body.detail);
      } catch (_err) {
        // ignore JSON parse errors on error responses
      }
      throw new Error(detail);
    }
    return res.json();
  }

  /**
   * Render clean HTML for a photo caption pill (e.g., "감정평가서1 · 사진용지 p.8 · 1200×900").
   * @param {Object|string|null} photoObj
   * @returns {string}
   */
  function renderCaptionBadge(photoObj) {
    ensureStyles();
    if (!photoObj) return '';

    if (typeof photoObj === 'string') {
      return (
        '<span class="pve-caption-pill is-ref">' +
        '<span class="pve-caption-text">물건 사진</span>' +
        '</span>'
      );
    }

    const caption = String(photoObj.caption || '물건 사진').trim();
    const category = String(photoObj.category || '').trim();
    const w = Number(photoObj.width || 0);
    const h = Number(photoObj.height || 0);
    const resText = w > 0 && h > 0 ? w + '×' + h : '';

    let cls = 'is-ref';
    if (category === '현장사진') cls = 'is-site';
    else if (category === '위치·지적도') cls = 'is-map';

    return (
      '<span class="pve-caption-pill ' + cls + '" title="' + escapeHtml(caption + (resText ? ' · ' + resText : '')) + '">' +
      (category ? '<span class="pve-caption-cat">' + escapeHtml(category) + '</span>' : '') +
      '<span class="pve-caption-text">' + escapeHtml(caption) + '</span>' +
      (resText ? '<span class="pve-caption-res">· ' + escapeHtml(resText) + '</span>' : '') +
      '</span>'
    );
  }

  /**
   * Render "[평가서 내 타 기호 사진 N장 더보기]" button when otherPhotos.length > 0.
   * Returns null when there are no other-symbol photos.
   * @param {Array<Object>} otherPhotos
   * @param {Function} [onToggle]
   * @returns {HTMLButtonElement|null}
   */
  function renderOtherSymbolToggle(otherPhotos, onToggle) {
    ensureStyles();
    if (!Array.isArray(otherPhotos) || otherPhotos.length === 0) {
      return null;
    }
    if (typeof document === 'undefined') {
      return null;
    }

    const count = otherPhotos.length;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'pve-other-symbol-btn';
    btn.dataset.expanded = 'false';
    btn.setAttribute('aria-pressed', 'false');
    btn.textContent = '평가서 내 타 기호 사진 ' + count + '장 더보기';

    btn.addEventListener('click', function () {
      const nextExpanded = btn.dataset.expanded !== 'true';
      btn.dataset.expanded = nextExpanded ? 'true' : 'false';
      btn.setAttribute('aria-pressed', nextExpanded ? 'true' : 'false');
      btn.classList.toggle('is-expanded', nextExpanded);
      btn.textContent = nextExpanded
        ? '타 기호 사진 ' + count + '장 접기'
        : '평가서 내 타 기호 사진 ' + count + '장 더보기';

      if (typeof onToggle === 'function') {
        onToggle(nextExpanded, otherPhotos, btn);
      }
    });

    return btn;
  }

  /**
   * Preload neighbor photo URLs into browser cache for 0ms instant prev/next switching.
   * @param {Array<string|Object>} photos
   * @param {number} currentIndex
   */
  function preloadNeighbors(photos, currentIndex) {
    if (!Array.isArray(photos) || photos.length <= 1 || typeof Image === 'undefined') {
      return;
    }
    const len = photos.length;
    const base = Number(currentIndex) || 0;
    const offsets = [-2, -1, 1, 2, 3];
    const seenIdx = new Set();

    for (let i = 0; i < offsets.length; i += 1) {
      const targetIdx = (((base + offsets[i]) % len) + len) % len;
      if (targetIdx === base || seenIdx.has(targetIdx)) continue;
      seenIdx.add(targetIdx);

      const entry = photos[targetIdx];
      const rawUrl = typeof entry === 'string' ? entry : (entry && entry.url ? entry.url : '');
      if (!rawUrl) continue;
      const fullUrl = String(rawUrl).replace(/[&?]downloadImageKind=THNL_NM/gi, '');
      if (preloadedUrls.has(fullUrl)) continue;

      if (preloadedUrls.size > 500) {
        preloadedUrls.clear();
      }
      preloadedUrls.add(fullUrl);
      const img = new Image();
      img.referrerPolicy = 'no-referrer';
      img.src = fullUrl;
    }
  }

  /**
   * Render clean mini category tabs: "현장사진만 (N)" (default active) and "위치도·지적도 (M)".
   * @param {number} sceneCount
   * @param {number} mapCount
   * @param {'scene'|'map'} activeTab
   * @param {Function} [onSwitch]
   * @returns {HTMLDivElement|null}
   */
  function renderCategoryTabs(sceneCount, mapCount, activeTab, onSwitch) {
    ensureStyles();
    if (typeof document === 'undefined') return null;

    const sCount = Math.max(0, Number(sceneCount) || 0);
    const mCount = Math.max(0, Number(mapCount) || 0);
    if (sCount === 0 && mCount === 0) return null;

    const current = activeTab === 'map' && mCount > 0 ? 'map' : 'scene';
    const wrap = document.createElement('div');
    wrap.className = 'pve-cat-tabs';
    wrap.setAttribute('role', 'tablist');
    wrap.setAttribute('aria-label', '사진 카테고리');

    const tabs = [
      { key: 'scene', label: '현장사진만 (' + sCount + ')', disabled: sCount === 0 },
    ];
    if (mCount > 0) {
      tabs.push({ key: 'map', label: '위치도·지적도 (' + mCount + ')', disabled: false });
    }

    tabs.forEach(function (t) {
      const btn = document.createElement('button');
      btn.type = 'button';
      const isActive = current === t.key;
      btn.className = 'pve-cat-tab' + (isActive ? ' is-active' : '');
      btn.dataset.pveTab = t.key;
      btn.setAttribute('role', 'tab');
      btn.setAttribute('aria-selected', isActive ? 'true' : 'false');
      if (t.disabled) btn.disabled = true;
      btn.textContent = t.label;

      btn.addEventListener('click', function () {
        if (t.disabled || t.key === current) return;
        if (typeof onSwitch === 'function') {
          onSwitch(t.key);
        }
      });

      wrap.appendChild(btn);
    });

    return wrap;
  }

  global.PhotoViewerEnhancer = {
    fetchAnalyzedGallery: fetchAnalyzedGallery,
    renderCaptionBadge: renderCaptionBadge,
    renderOtherSymbolToggle: renderOtherSymbolToggle,
    preloadNeighbors: preloadNeighbors,
    renderCategoryTabs: renderCategoryTabs,
  };
})(window);
