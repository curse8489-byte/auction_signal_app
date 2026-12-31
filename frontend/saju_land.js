/**
 * saju_land.js v4 — 「🔮 내 사주 맞춤 땅·부동산 · 🚨 사면 큰일 나는 땅 · 📅 사주 경공매 길일·흉일 달력」
 * - Saju-First Deep Matching (default safety_lock = false): 지분·특수물건을 1차원 배제하지 않고
 *   ① 순수 사주×땅 궁합 (`saju_core_score`) + ② 내 사주 원국(비겁·관살·인성·식상) 기준 지분/특수권리 해결력·적용 법률 2축 투명 표시
 * - 3대 모드 통합 전환:
 *   1. ✅ 사주 맞춤 매물 (순수 사주궁합순 · 전 물건 88×64 실사진 썸네일 · 지목·세부유형 · 권리 해결력 · 법률/임장 포인트)
 *   2. 🚨 사면 큰일 나는 매물 (사주 기신 이중충돌 + 치명적 지뢰 집중 경고)
 *   3. 📅 사주 경공매 길일·흉일 달력 (월간 7열 일진 달력 × 일별 실제 경매/공매/파산 매각기일 물건 연동)
 */
(function (global) {
  'use strict';

  const ALL_17_REGIONS = [
    '서울', '경기', '인천', '부산', '대구', '대전', '광주', '울산', '세종',
    '강원', '충북', '충남', '전북', '전남', '경북', '경남', '제주',
  ];

  function getDefaultCalendarYM() {
    const now = new Date();
    let y = now.getFullYear();
    let m = now.getMonth() + 1;
    // Near month-end (>= 25th), open on the upcoming full auction month (e.g. 2026-12-27 -> 2027-01)
    if (now.getDate() >= 25) {
      m += 1;
      if (m > 12) {
        m = 1;
        y += 1;
      }
    }
    return { year: y, month: m };
  }

  const initYM = getDefaultCalendarYM();

  const SAVED_SAJU_KEY = 'auction_saved_saju_profiles_v1';
  const LAST_SAJU_KEY = 'auction_last_saju_input_v1';

  const SAJU_SPECIAL_RIGHT_CHIPS = [
    { key: '유치권', label: '유치권', match: (it) => hasRight(it, '유치권') },
    { key: '법정지상권', label: '법정지상권', match: (it) => hasRight(it, '법정지상권') },
    { key: '선순위임차인', label: '선순위임차인', match: (it) => hasRight(it, '선순위임차인') || hasRight(it, '대항력') },
    { key: '임차권등기', label: '임차권등기', match: (it) => hasRight(it, '임차권등기') },
    { key: '위반건축물', label: '위반건축물', match: (it) => hasRight(it, '위반건축물') },
    { key: '분묘기지권', label: '분묘기지권', match: (it) => hasRight(it, '분묘') },
    { key: '제시외(매각제외)', label: '제시외(매각제외)', match: (it) => hasRight(it, '매각제외') || hasRight(it, '건물만매각') || hasRight(it, '토지만매각') },
    { key: '농취증필요', label: '농취증필요', match: (it) => Number(it.farmland_cert_required) === 1 || hasRight(it, '농취증') },
    { key: '맹지', label: '맹지', match: (it) => String(it.road_status || '').includes('맹지') || hasRight(it, '맹지') },
    { key: '사유지도로', label: '사유지·세로(불)', match: (it) => String(it.road_status || '').includes('사유지') || String(it.road_status || '').includes('차량불가') },
    { key: '대지권미등기', label: '대지권미등기·별도', match: (it) => hasRight(it, '대지권미등기') || hasRight(it, '별도등기') },
    { key: '형식적경매', label: '형식적경매', match: (it) => hasRight(it, '형식적경매') },
    { key: '재매각', label: '재매각·명도', match: (it) => hasRight(it, '재매각') || String(it.status || '') === '재매각' },
    { key: '당해세', label: '당해세·공매특수', match: (it) => hasRight(it, '당해세') },
  ];

  function hasRight(it, kw) {
    const arr = Array.isArray(it && it.special_rights) ? it.special_rights : [];
    const dtags = Array.isArray(it && it.danger_tags) ? it.danger_tags : [];
    return arr.some((r) => String(r || '').includes(kw)) || dtags.some((t) => String(t || '').includes(kw));
  }

  function isShareProp(it) {
    return Boolean(it && it.is_share) || hasRight(it, '지분');
  }

  function loadSavedSajuProfiles() {
    try {
      const raw = global.localStorage ? global.localStorage.getItem(SAVED_SAJU_KEY) : '';
      const arr = raw ? JSON.parse(raw) : [];
      return Array.isArray(arr) ? arr : [];
    } catch {
      return [];
    }
  }

  function persistSavedSajuProfiles(list) {
    try {
      if (global.localStorage) {
        global.localStorage.setItem(SAVED_SAJU_KEY, JSON.stringify(list));
      }
    } catch { /* noop */ }
  }

  function saveLastSajuInput(obj) {
    try {
      if (global.localStorage) {
        global.localStorage.setItem(LAST_SAJU_KEY, JSON.stringify(obj));
      }
    } catch { /* noop */ }
  }

  function loadLastSajuInput() {
    try {
      const raw = global.localStorage ? global.localStorage.getItem(LAST_SAJU_KEY) : '';
      return raw ? JSON.parse(raw) : null;
    } catch {
      return null;
    }
  }

  const state = {
    initialized: false,
    lastMatch: null,
    lastQuery: null,
    loading: false,
    calendar: 'solar', // 'solar' | 'lunar' | 'lunar_leap'
    gender: '남',      // '남' | '여'
    unknownTime: false,
    viewMode: 'good',  // 'good' | 'danger' | 'calendar'
    catFilter: '전체',
    regionChip: '전체',
    shareFilter: 'all', // 'all' | 'exclude_share' | 'share_only'
    excludedRights: new Set(),
    sortBy: 'fit_desc',
    page: 1,
    pageSize: 50,
    // Monthly Saju Auction Calendar state
    calYear: initYM.year,
    calMonth: initYM.month,
    calCache: {},
    calLoading: false,
    calError: '',
    selectedCalDate: '',
    calDaySourceFilter: '전체',
    calTimelineMode: 'court', // 'court' | 'onbid'
    calExcludeShare: false,
  };

  function esc(v) {
    return String(v == null ? '' : v)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function fmtWon(v) {
    const n = Number(v || 0);
    if (!n) return '-';
    const eok = Math.floor(n / 100000000);
    const man = Math.round((n % 100000000) / 10000);
    if (eok > 0 && man > 0) return `${eok}억 ${man.toLocaleString('ko-KR')}만`;
    if (eok > 0) return `${eok}억`;
    if (man > 0) return `${man.toLocaleString('ko-KR')}만`;
    return `${n.toLocaleString('ko-KR')}원`;
  }

  function fmtPyeong(m2) {
    const v = Number(m2 || 0);
    if (!v) return '-';
    return `${(v / 3.3058).toFixed(1)}평`;
  }

  const THUMB_FALLBACK_SVG =
    'data:image/svg+xml;charset=UTF-8,' +
    encodeURIComponent(
      '<svg xmlns="http://www.w3.org/2000/svg" width="88" height="64" viewBox="0 0 88 64">' +
      '<rect width="88" height="64" rx="7" fill="#f1f5f9"/>' +
      '<path d="M26 42l12-14 10 11 7-8 11 11H26z" fill="#cbd5e1"/>' +
      '<circle cx="34" cy="22" r="4" fill="#cbd5e1"/>' +
      '<text x="44" y="56" font-family="sans-serif" font-size="9" font-weight="700" fill="#64748b" text-anchor="middle">이미지 준비중</text>' +
      '</svg>'
    );

  function renderThumbHtml(item) {
    const src = item.thumb_url || `/api/properties/${item.id}/thumb-image`;
    const alt = esc(item.detailed_type || item.property_type || '매물 사진');
    return `
      <div style="width:88px;height:64px;border-radius:8px;overflow:hidden;border:1px solid #cbd5e1;background:#f1f5f9;flex-shrink:0;position:relative;">
        <img
          src="${esc(src)}"
          alt="${alt}"
          loading="lazy"
          width="88"
          height="64"
          onerror="this.onerror=null;this.src='${THUMB_FALLBACK_SVG}';"
          style="width:88px;height:64px;object-fit:cover;display:block;"
        />
      </div>
    `;
  }

  const ELEM_COLORS = {
    '목(木)': { bg: '#dcfce7', fg: '#166534', bar: '#16a34a' },
    '화(火)': { bg: '#fee2e2', fg: '#991b1b', bar: '#dc2626' },
    '토(土)': { bg: '#fef9c3', fg: '#854d0e', bar: '#ca8a04' },
    '금(金)': { bg: '#e2e8f0', fg: '#334155', bar: '#475569' },
    '수(水)': { bg: '#dbeafe', fg: '#1e40af', bar: '#2563eb' },
  };
  const RAW_ELEM_KEY = { '木': '목(木)', '火': '화(火)', '土': '토(土)', '金': '금(金)', '水': '수(水)' };

  const CAL_GRADE_STYLE = {
    best_bid: {
      cellBg: '#f0fdf4',
      cellBorder: '#86efac',
      pillBg: '#16a34a',
      pillFg: '#ffffff',
      pillText: '🟢 낙찰대길',
      bannerBg: '#ecfdf5',
      bannerBorder: '#4ade80',
      bannerFg: '#14532d',
    },
    good_transfer: {
      cellBg: '#eff6ff',
      cellBorder: '#93c5fd',
      pillBg: '#2563eb',
      pillFg: '#ffffff',
      pillText: '🔵 이전·계약길일',
      bannerBg: '#eff6ff',
      bannerBorder: '#60a5fa',
      bannerFg: '#1e3a8a',
    },
    avoid: {
      cellBg: '#fef2f2',
      cellBorder: '#fca5a5',
      pillBg: '#dc2626',
      pillFg: '#ffffff',
      pillText: '🔴 흉일·주의',
      bannerBg: '#fef2f2',
      bannerBorder: '#f87171',
      bannerFg: '#7f1d1d',
    },
    normal: {
      cellBg: '#ffffff',
      cellBorder: '#e2e8f0',
      pillBg: '#fef3c7',
      pillFg: '#92400e',
      pillText: '🟡 평',
      bannerBg: '#fffbeb',
      bannerBorder: '#fcd34d',
      bannerFg: '#78350f',
    },
  };

  function syncToggleButtons(container) {
    if (!container) return;
    container.querySelectorAll('[data-saju-cal]').forEach((btn) => {
      const act = btn.dataset.sajuCal === state.calendar;
      btn.style.background = act ? '#1d4ed8' : '#ffffff';
      btn.style.color = act ? '#ffffff' : '#475569';
      btn.style.borderColor = act ? '#1d4ed8' : '#cbd5e1';
      btn.setAttribute('aria-pressed', act ? 'true' : 'false');
    });
    container.querySelectorAll('[data-saju-gender]').forEach((btn) => {
      const act = btn.dataset.sajuGender === state.gender;
      btn.style.background = act ? '#1e293b' : '#ffffff';
      btn.style.color = act ? '#ffffff' : '#475569';
      btn.style.borderColor = act ? '#1e293b' : '#cbd5e1';
      btn.setAttribute('aria-pressed', act ? 'true' : 'false');
    });
  }

  function renderShell(container) {
    const regionOptions = ALL_17_REGIONS.map((r) => `<option value="${esc(r)}">${esc(r)}</option>`).join('');

    container.innerHTML = `
      <section style="background:linear-gradient(135deg,#0f172a 0%,#1e3a8a 62%,#312e81 100%);color:#fff;border-radius:14px;padding:16px 20px;margin-bottom:16px;box-shadow:0 6px 20px rgba(15,23,42,0.12);">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:12px;">
          <div>
            <h2 style="margin:0 0 3px 0;font-size:19px;font-weight:800;letter-spacing:-0.02em;">🔮 내 사주 맞춤 땅·부동산 · 지뢰 경고 · 경공매 길일 달력</h2>
            <p style="margin:0;font-size:12.3px;color:#cbd5e1;">
              정밀 만세력 × 고전명리 8,568카드 기준으로 <strong>① 순수 사주×땅 궁합 + 권리 해결력 해설</strong>, <strong>② 사면 큰일 나는 지뢰 매물</strong>, <strong>③ 일진별 실경공매 길일·흉일 달력</strong>을 제공합니다.
            </p>
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
            <button type="button" id="btnSaveSajuProfile" style="padding:6px 12px;border-radius:8px;border:1px solid rgba(253,224,71,0.55);background:rgba(250,204,21,0.18);color:#fef08a;font-size:11.8px;font-weight:800;cursor:pointer;" title="현재 입력한 양력/음력·생년월일시·성별을 브라우저에 영구 저장합니다">💾 이 사주 저장</button>
            <button type="button" id="btnSajuExample1" style="padding:6px 12px;border-radius:8px;border:1px solid rgba(255,255,255,0.28);background:rgba(255,255,255,0.12);color:#f8fafc;font-size:11.8px;font-weight:700;cursor:pointer;">예시 입력 (음력 700904 0430 여)</button>
          </div>
        </div>

        <form id="sajuLandForm" style="background:#ffffff;color:#0f172a;border-radius:12px;padding:14px 16px;display:flex;flex-direction:column;gap:12px;">
          <!-- Saved Saju Profiles Bar -->
          <div id="sajuSavedProfilesBar" style="display:none;align-items:center;gap:6px;flex-wrap:wrap;padding-bottom:10px;border-bottom:1px dashed #cbd5e1;"></div>
          <!-- Row 1: Structured Saju Input (양력/음력/윤달 + 생년월일시 자동띄어쓰기 + 남/여 + 실행) -->
          <div style="display:flex;flex-wrap:wrap;gap:10px;align-items:flex-end;">
            <div style="flex:0 0 auto;">
              <span style="display:block;font-size:11.8px;font-weight:700;color:#475569;margin-bottom:5px;">양력 · 음력</span>
              <div role="group" aria-label="양력 음력 구분" style="display:inline-flex;border-radius:8px;overflow:hidden;">
                <button type="button" data-saju-cal="solar" style="padding:8px 13px;border:1.5px solid #1d4ed8;border-radius:8px 0 0 8px;background:#1d4ed8;color:#fff;font-size:13px;font-weight:700;cursor:pointer;">양력</button>
                <button type="button" data-saju-cal="lunar" style="padding:8px 13px;border:1.5px solid #cbd5e1;border-left:none;background:#fff;color:#475569;font-size:13px;font-weight:700;cursor:pointer;">음력</button>
                <button type="button" data-saju-cal="lunar_leap" style="padding:8px 12px;border:1.5px solid #cbd5e1;border-left:none;border-radius:0 8px 8px 0;background:#fff;color:#475569;font-size:13px;font-weight:700;cursor:pointer;">윤달</button>
              </div>
            </div>

            <div style="flex:1 1 250px;min-width:220px;">
              <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:5px;">
                <label for="sajuBirthInput" style="font-size:11.8px;font-weight:700;color:#475569;">생년월일 6자리 · 출생시간 4자리 <span style="font-weight:500;color:#94a3b8;">(6자리 치면 자동 띄어쓰기 · 8자리도 가능)</span></label>
                <label style="display:inline-flex;align-items:center;gap:4px;font-size:11.5px;font-weight:700;color:#475569;cursor:pointer;">
                  <input id="sajuUnknownTime" type="checkbox" style="margin:0;" />
                  <span>시간 모름(삼주)</span>
                </label>
              </div>
              <input id="sajuBirthInput" type="text" inputmode="numeric" autocomplete="off"
                placeholder="예: 970704 1907 (6자리만 치면 자동 띄어쓰기 — 19 안 붙여도 됨)"
                style="width:100%;padding:8.5px 12px;border:1.5px solid #cbd5e1;border-radius:8px;font-size:14px;font-weight:700;letter-spacing:0.03em;box-sizing:border-box;" />
            </div>

            <div style="flex:0 0 auto;">
              <span style="display:block;font-size:11.8px;font-weight:700;color:#475569;margin-bottom:5px;">성별</span>
              <div role="group" aria-label="성별 선택" style="display:inline-flex;border-radius:8px;overflow:hidden;">
                <button type="button" data-saju-gender="남" style="padding:8px 16px;border:1.5px solid #1e293b;border-radius:8px 0 0 8px;background:#1e293b;color:#fff;font-size:13px;font-weight:700;cursor:pointer;">남</button>
                <button type="button" data-saju-gender="여" style="padding:8px 16px;border:1.5px solid #cbd5e1;border-left:none;border-radius:0 8px 8px 0;background:#fff;color:#475569;font-size:13px;font-weight:700;cursor:pointer;">여</button>
              </div>
            </div>

            <div style="flex:0 0 auto;">
              <button type="submit" id="btnRunSajuMatch" class="btn btn-primary" style="padding:9px 22px;font-size:13.5px;font-weight:800;border-radius:8px;white-space:nowrap;">🔮 사주 땅 · 길일 달력 분석</button>
            </div>
          </div>

          <!-- Row 2: Real-Estate Filters (Default #sajuSafetyLock UNCHECKED for Saju-First Deep Matching!) -->
          <div style="display:grid;grid-template-columns:160px 200px 180px minmax(220px,1fr);gap:10px;align-items:center;padding-top:10px;border-top:1px solid #e2e8f0;">
            <div>
              <label for="sajuMaxPrice" style="display:block;font-size:11.3px;font-weight:700;color:#64748b;margin-bottom:3px;">예산 상한 (최저가)</label>
              <select id="sajuMaxPrice" style="width:100%;padding:7px 10px;border:1.5px solid #cbd5e1;border-radius:8px;font-size:12.8px;font-weight:600;background:#f8fafc;">
                <option value="" selected>전체 예산 (제한 없음)</option>
                <option value="50000000">5천만 이하</option>
                <option value="100000000">1억 이하</option>
                <option value="200000000">2억 이하</option>
                <option value="300000000">3억 이하</option>
                <option value="500000000">5억 이하</option>
                <option value="1000000000">10억 이하</option>
              </select>
            </div>
            <div>
              <label for="sajuPropType" style="display:block;font-size:11.3px;font-weight:700;color:#64748b;margin-bottom:3px;">물건종류</label>
              <select id="sajuPropType" style="width:100%;padding:7px 10px;border:1.5px solid #cbd5e1;border-radius:8px;font-size:12.8px;font-weight:600;background:#f8fafc;">
                <option value="전체" selected>전체 부동산 (임의 제외 없음)</option>
                <option value="순수땅">⛰️ 순수 땅만 (임야·토지·농지)</option>
                <option value="땅중심">🏞️ 땅·실물 중심 (토지·단독·상가)</option>
                <option value="임야">임야</option>
                <option value="토지">토지</option>
                <option value="농지">농지</option>
                <option value="아파트">아파트</option>
                <option value="다세대/빌라">다세대/빌라</option>
                <option value="오피스텔">오피스텔</option>
                <option value="단독주택">단독/다가구</option>
                <option value="근린상가">근린상가</option>
                <option value="공장/창고">공장/창고</option>
              </select>
            </div>
            <div>
              <label for="sajuRegionFilter" style="display:block;font-size:11.3px;font-weight:700;color:#64748b;margin-bottom:3px;">희망 지역</label>
              <select id="sajuRegionFilter" style="width:100%;padding:7px 10px;border:1.5px solid #cbd5e1;border-radius:8px;font-size:12.8px;font-weight:600;background:#f8fafc;">
                <option value="전체" selected>전국 17개 시·도 전체</option>
                ${regionOptions}
              </select>
            </div>
            <label style="display:inline-flex;align-items:center;gap:7px;font-size:12px;font-weight:700;color:#334155;cursor:pointer;padding-top:14px;line-height:1.4;">
              <input id="sajuSafetyLock" type="checkbox" style="flex-shrink:0;" />
              <span>지분·특수물건 추천에서 숨기기 (선택)</span>
            </label>
          </div>
        </form>
      </section>

      <div id="sajuResultSlot">
        <div style="background:#fff;border:1px solid #e2e8f0;border-radius:14px;padding:32px 20px;text-align:center;color:#64748b;">
          <div style="font-size:28px;margin-bottom:8px;">🗺️</div>
          <div style="font-size:14.5px;font-weight:700;color:#1e293b;margin-bottom:6px;">양력/음력 · 생년월일시 · 성별을 입력하면 순수 사주궁합 매물·권리해결력·길일 달력을 한 번에 분석합니다</div>
          <div style="font-size:12.5px;">생년월일 6자리(예: <code>970704</code>)를 치면 자동으로 한 칸 띄어져 바로 시간(<code>1907</code>)을 이어 입력할 수 있습니다. (19 안 붙여도 됩니다)</div>
        </div>
      </div>
    `;

    const form = container.querySelector('#sajuLandForm');
    const inp = container.querySelector('#sajuBirthInput');
    const unkChk = container.querySelector('#sajuUnknownTime');
    const lockChk = container.querySelector('#sajuSafetyLock');
    const btnEx = container.querySelector('#btnSajuExample1');
    const btnSaveProfile = container.querySelector('#btnSaveSajuProfile');

    function calLabel(c) {
      return c === 'lunar_leap' ? '윤달' : (c === 'lunar' ? '음력' : '양력');
    }

    function renderSavedProfilesBar() {
      const bar = container.querySelector('#sajuSavedProfilesBar');
      if (!bar) return;
      const list = loadSavedSajuProfiles();
      if (!list.length) {
        bar.style.display = 'none';
        bar.innerHTML = '';
        return;
      }
      bar.style.display = 'flex';
      bar.innerHTML = `
        <span style="font-size:11.5px;font-weight:800;color:#475569;margin-right:2px;">💾 저장된 사주:</span>
        ${list.map((p, idx) => `
          <span style="display:inline-flex;align-items:center;gap:4px;background:#eef2ff;border:1px solid #c7d2fe;color:#312e81;border-radius:999px;padding:3px 6px 3px 10px;font-size:11.8px;font-weight:700;">
            <button type="button" data-load-saju-idx="${idx}" style="border:none;background:transparent;color:inherit;font:inherit;cursor:pointer;padding:0;" title="클릭하면 이 사주로 즉시 분석합니다">
              📌 ${esc(p.name ? `${p.name} · ` : '')}${esc(calLabel(p.calendar))} ${esc(p.birth_input)} ${esc(p.gender)}
            </button>
            <button type="button" data-del-saju-idx="${idx}" style="border:none;background:#e0e7ff;color:#4338ca;border-radius:50%;width:16px;height:16px;line-height:14px;font-size:11px;font-weight:800;cursor:pointer;padding:0;" title="삭제">&times;</button>
          </span>
        `).join('')}
      `;
      bar.querySelectorAll('[data-load-saju-idx]').forEach((b) => {
        b.addEventListener('click', () => {
          const item = loadSavedSajuProfiles()[Number(b.dataset.loadSajuIdx)];
          if (!item) return;
          state.calendar = item.calendar || 'solar';
          state.gender = item.gender || '남';
          state.unknownTime = Boolean(item.unknown_time);
          if (unkChk) unkChk.checked = state.unknownTime;
          if (inp) inp.value = item.birth_input || '';
          syncToggleButtons(container);
          runMatch();
        });
      });
      bar.querySelectorAll('[data-del-saju-idx]').forEach((b) => {
        b.addEventListener('click', () => {
          const idx = Number(b.dataset.delSajuIdx);
          const cur = loadSavedSajuProfiles();
          cur.splice(idx, 1);
          persistSavedSajuProfiles(cur);
          renderSavedProfilesBar();
        });
      });
    }

    if (btnSaveProfile) {
      btnSaveProfile.addEventListener('click', () => {
        const curVal = (inp ? inp.value : '').trim();
        if (!curVal) {
          alert('저장할 생년월일시를 먼저 입력해 주세요. (예: 970704 1907)');
          return;
        }
        const defaultName = '';
        const nameInput = global.prompt('저장할 사주 별칭을 입력하세요 (비워두면 생년월일시로 바로 저장됩니다):', defaultName);
        if (nameInput === null) return;
        const entry = {
          name: String(nameInput || '').trim().slice(0, 20),
          calendar: state.calendar,
          gender: state.gender,
          unknown_time: state.unknownTime,
          birth_input: curVal,
          saved_at: new Date().toISOString(),
        };
        const list = loadSavedSajuProfiles().filter(
          (x) => !(x.calendar === entry.calendar && x.birth_input === entry.birth_input && x.gender === entry.gender)
        );
        list.unshift(entry);
        persistSavedSajuProfiles(list.slice(0, 12));
        renderSavedProfilesBar();
      });
    }

    // Restore last used Saju automatically so user doesn't have to retype every time!
    const lastSaved = loadLastSajuInput();
    if (lastSaved && lastSaved.birth_input) {
      state.calendar = lastSaved.calendar || 'solar';
      state.gender = lastSaved.gender || '남';
      state.unknownTime = Boolean(lastSaved.unknown_time);
      if (unkChk) unkChk.checked = state.unknownTime;
      if (inp) inp.value = lastSaved.birth_input;
    }

    syncToggleButtons(container);
    renderSavedProfilesBar();

    container.querySelectorAll('[data-saju-cal]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.calendar = btn.dataset.sajuCal || 'solar';
        syncToggleButtons(container);
      });
    });

    container.querySelectorAll('[data-saju-gender]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.gender = btn.dataset.sajuGender || '남';
        syncToggleButtons(container);
      });
    });

    if (unkChk) {
      unkChk.addEventListener('change', () => {
        state.unknownTime = Boolean(unkChk.checked);
        if (inp) {
          if (state.unknownTime) {
            const digits = inp.value.replace(/[^0-9]/g, '');
            const is8 = /^(?:19[2-9]\d|20[0-2]\d)/.test(digits) && digits.length >= 8;
            inp.value = digits.slice(0, is8 ? 8 : 6);
            inp.placeholder = '예: 970704 (생년월일 6자리만 입력 — 삼주 산출)';
          } else {
            inp.placeholder = '예: 970704 1907 (6자리만 치면 자동 띄어쓰기 — 19 안 붙여도 됨)';
          }
        }
      });
    }

    if (lockChk) {
      lockChk.addEventListener('change', () => {
        if (state.lastMatch && !state.loading) {
          runMatch();
        }
      });
    }

    if (inp) {
      inp.addEventListener('input', (ev) => {
        const raw = inp.value;
        const isDelete = ev.inputType && ev.inputType.startsWith('delete');

        let detected = false;
        if (/윤달|윤/.test(raw)) { state.calendar = 'lunar_leap'; detected = true; }
        else if (/음력|음/.test(raw)) { state.calendar = 'lunar'; detected = true; }
        else if (/양력|양/.test(raw)) { state.calendar = 'solar'; detected = true; }
        if (/여자|여성|여/.test(raw)) { state.gender = '여'; detected = true; }
        else if (/남자|남성|남/.test(raw)) { state.gender = '남'; detected = true; }
        if (detected) syncToggleButtons(container);

        // Preserve user's explicit space (either 6-digit '970704 1907' or 8-digit '19970704 1907')
        const manual6 = raw.trimStart().match(/^(\d{6})\s+(\d{0,4})/);
        if (manual6) {
          inp.value = state.unknownTime ? manual6[1] : `${manual6[1]} ${manual6[2]}`;
          return;
        }
        const manual8 = raw.trimStart().match(/^(\d{8})\s+(\d{0,4})/);
        if (manual8) {
          inp.value = state.unknownTime ? manual8[1] : `${manual8[1]} ${manual8[2]}`;
          return;
        }

        const rawDigits = raw.replace(/[^0-9]/g, '');
        // Default to 6-digit YYMMDD (e.g. 970704 -> '970704 1907') without requiring '19'!
        // Only switch to 8-digit YYYYMMDD when user explicitly types a 19xx year (1920~1999) or pastes 11~12 digits starting with 19/20.
        const is8DigitMode =
          /^19[2-9]/.test(rawDigits) ||
          (/^(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])/.test(rawDigits) && rawDigits.length >= 11);
        const splitAt = is8DigitMode ? 8 : 6;
        const maxLen = state.unknownTime ? splitAt : (splitAt + 4);
        const digits = rawDigits.slice(0, maxLen);

        if (state.unknownTime) {
          inp.value = digits;
          return;
        }
        if (digits.length > splitAt) {
          inp.value = `${digits.slice(0, splitAt)} ${digits.slice(splitAt, splitAt + 4)}`;
        } else if (digits.length === splitAt && !isDelete) {
          inp.value = `${digits} `;
        } else {
          inp.value = digits;
        }
      });
    }

    if (btnEx) {
      btnEx.addEventListener('click', () => {
        state.calendar = 'lunar';
        state.gender = '여';
        state.unknownTime = false;
        if (unkChk) unkChk.checked = false;
        syncToggleButtons(container);
        if (inp) inp.value = '700904 0430';
        runMatch();
      });
    }
    if (form) {
      form.addEventListener('submit', (e) => {
        e.preventDefault();
        runMatch();
      });
    }
  }

  async function runMatch() {
    const slot = document.getElementById('sajuResultSlot');
    const btn = document.getElementById('btnRunSajuMatch');
    const rawVal = (document.getElementById('sajuBirthInput')?.value || '').trim();
    const maxPriceRaw = document.getElementById('sajuMaxPrice')?.value || '';
    const propertyType = document.getElementById('sajuPropType')?.value || '전체';
    const region = document.getElementById('sajuRegionFilter')?.value || '전체';
    const safetyLock = Boolean(document.getElementById('sajuSafetyLock')?.checked);
    const unknownTime = Boolean(document.getElementById('sajuUnknownTime')?.checked);

    const parts = rawVal.split(/\s+/).filter(Boolean);
    const birthDate = (parts[0] || '').replace(/[^0-9]/g, '');
    const birthTime = unknownTime ? '' : (parts[1] || '').replace(/[^0-9]/g, '');

    if (!birthDate) {
      slot.innerHTML = `<div style="background:#fffbeb;border:1px solid #fcd34d;border-radius:12px;padding:16px;color:#92400e;font-weight:700;">생년월일 6자리(또는 8자리)를 입력해 주세요. (예: 970704 1907 — 숫자 6자리를 치면 자동으로 한 칸 띄어집니다)</div>`;
      return;
    }

    state.loading = true;
    state.viewMode = 'good';
    state.catFilter = '전체';
    state.regionChip = '전체';
    state.sortBy = 'fit_desc';
    state.page = 1;
    state.calCache = {};
    state.selectedCalDate = '';
    state.calDaySourceFilter = '전체';
    state.calError = '';

    const reqPayload = {
      birth_input: rawVal,
      calendar: state.calendar,
      gender: state.gender,
      birth_date: birthDate,
      birth_time: birthTime,
      unknown_time: unknownTime,
      max_price: maxPriceRaw ? Number(maxPriceRaw) : null,
      property_type: propertyType,
      region: region,
      safety_lock: safetyLock,
      limit: null,
    };
    state.lastQuery = reqPayload;
    saveLastSajuInput({
      birth_input: rawVal,
      calendar: state.calendar,
      gender: state.gender,
      unknown_time: unknownTime,
    });

    if (btn) {
      btn.disabled = true;
      btn.textContent = '사주 궁합 · 권리 분석 중...';
    }
    slot.innerHTML = `<div style="background:#fff;border:1px solid #e2e8f0;border-radius:14px;padding:30px;text-align:center;color:#334155;font-weight:600;">🔮 정밀 만세력 · 고전 명리 DB · 순수 사주궁합 &amp; 원국 권리해결력 전수 분석 중...</div>`;

    try {
      const resp = await fetch('/api/saju/match-lands', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(reqPayload),
      });
      const data = await resp.json();
      if (!resp.ok || !data.ok) {
        slot.innerHTML = `<div style="background:#fef2f2;border:1.5px solid #fca5a5;border-radius:12px;padding:16px;color:#991b1b;font-weight:700;">${esc(data.message || data.detail || '분석 실패')}</div>`;
        return;
      }
      state.lastMatch = data;
      renderResult(data);
    } catch (err) {
      slot.innerHTML = `<div style="background:#fef2f2;border:1.5px solid #fca5a5;border-radius:12px;padding:16px;color:#991b1b;font-weight:700;">오류 발생: ${esc(err.message)}</div>`;
    } finally {
      state.loading = false;
      if (btn) {
        btn.disabled = false;
        btn.textContent = '🔮 사주 땅 · 길일 달력 분석';
      }
    }
  }

  function getActiveSourceList() {
    if (!state.lastMatch) return [];
    return state.viewMode === 'danger'
      ? (Array.isArray(state.lastMatch.danger_items) ? state.lastMatch.danger_items : [])
      : (Array.isArray(state.lastMatch.items) ? state.lastMatch.items : []);
  }

  function getFilteredAndSortedItems() {
    const all = getActiveSourceList();
    let filtered = all;
    if (state.catFilter !== '전체') {
      filtered = filtered.filter((it) => it.cat_group === state.catFilter);
    }
    if (state.regionChip !== '전체') {
      filtered = filtered.filter((it) => it.region === state.regionChip);
    }
    if (state.shareFilter === 'exclude_share') {
      filtered = filtered.filter((it) => !isShareProp(it));
    } else if (state.shareFilter === 'share_only') {
      filtered = filtered.filter((it) => isShareProp(it));
    }
    if (state.excludedRights && state.excludedRights.size > 0) {
      const activeMatchers = SAJU_SPECIAL_RIGHT_CHIPS.filter((c) => state.excludedRights.has(c.key));
      if (activeMatchers.length) {
        filtered = filtered.filter((it) => !activeMatchers.some((m) => m.match(it)));
      }
    }

    const copy = filtered.slice();
    const isDanger = state.viewMode === 'danger';
    const numPosAsc = (v) => (Number(v || 0) > 0 ? Number(v) : Number.MAX_SAFE_INTEGER);
    const numPosDesc = (v) => (Number(v || 0) > 0 ? Number(v) : -1);
    const areaVal = (it) => Math.max(Number(it.land_area_m2 || 0), Number(it.building_area_m2 || 0));
    const discRatio = (it) => {
      const ap = Number(it.appraisal_price || 0);
      const mp = Number(it.min_price || 0);
      if (ap > 0 && mp > 0) return mp / ap;
      return Number(it.discount_pct || 0) > 0 ? Number(it.discount_pct) / 100 : null;
    };
    const dateKey = (it, desc) => {
      const s = String(it.sale_date || '').trim();
      if (!s || s.startsWith('2999')) return desc ? '0000-00-00' : '9999-99-99';
      return s;
    };
    const coreScore = (it) => Number(it.saju_core_score ?? it.saju_fit_score ?? 0);

    const sk = state.sortBy || 'fit_desc';
    if (sk === 'price_asc') {
      copy.sort((a, b) => numPosAsc(a.min_price) - numPosAsc(b.min_price) || coreScore(b) - coreScore(a));
    } else if (sk === 'price_desc') {
      copy.sort((a, b) => numPosDesc(b.min_price) - numPosDesc(a.min_price) || coreScore(b) - coreScore(a));
    } else if (sk === 'appraisal_asc') {
      copy.sort((a, b) => numPosAsc(a.appraisal_price) - numPosAsc(b.appraisal_price) || coreScore(b) - coreScore(a));
    } else if (sk === 'appraisal_desc') {
      copy.sort((a, b) => numPosDesc(b.appraisal_price) - numPosDesc(a.appraisal_price) || coreScore(b) - coreScore(a));
    } else if (sk === 'discount_desc') {
      // 할인율 높은순 = 최저가율(min/appraisal) 낮은순!
      copy.sort((a, b) => {
        const ra = discRatio(a); const rb = discRatio(b);
        return (ra === null ? 99 : ra) - (rb === null ? 99 : rb) || numPosAsc(a.min_price) - numPosAsc(b.min_price);
      });
    } else if (sk === 'discount_asc') {
      // 할인율 낮은순 = 최저가율(min/appraisal) 높은순!
      copy.sort((a, b) => {
        const ra = discRatio(a); const rb = discRatio(b);
        return (rb === null ? -1 : rb) - (ra === null ? -1 : ra) || numPosDesc(b.min_price) - numPosDesc(a.min_price);
      });
    } else if (sk === 'sale_date_asc') {
      copy.sort((a, b) => dateKey(a, false).localeCompare(dateKey(b, false)) || numPosAsc(a.min_price) - numPosAsc(b.min_price));
    } else if (sk === 'sale_date_desc') {
      copy.sort((a, b) => dateKey(b, true).localeCompare(dateKey(a, true)) || numPosAsc(a.min_price) - numPosAsc(b.min_price));
    } else if (sk === 'fail_desc') {
      copy.sort((a, b) => Number(b.fail_count || 0) - Number(a.fail_count || 0) || numPosAsc(a.min_price) - numPosAsc(b.min_price));
    } else if (sk === 'fail_asc') {
      copy.sort((a, b) => Number(a.fail_count || 0) - Number(b.fail_count || 0) || numPosAsc(a.min_price) - numPosAsc(b.min_price));
    } else if (sk === 'area_desc' || sk === 'land_desc') {
      copy.sort((a, b) => numPosDesc(areaVal(b)) - numPosDesc(areaVal(a)) || coreScore(b) - coreScore(a));
    } else if (sk === 'area_asc') {
      copy.sort((a, b) => numPosAsc(areaVal(a)) - numPosAsc(areaVal(b)) || coreScore(b) - coreScore(a));
    } else if (sk === 'fit_asc') {
      copy.sort((a, b) => coreScore(a) - coreScore(b) || numPosAsc(a.min_price) - numPosAsc(b.min_price));
    } else if (isDanger) {
      copy.sort((a, b) => (b.saju_fit_score || 0) - (a.saju_fit_score || 0) || (a.saju_core_score || 0) - (b.saju_core_score || 0));
    } else {
      copy.sort((a, b) => coreScore(b) - coreScore(a) || numPosAsc(a.min_price) - numPosAsc(b.min_price));
    }
    return copy;
  }

  function renderFilterBars() {
    const data = state.lastMatch;
    if (!data) return;
    const catBar = document.getElementById('sajuCatTabsBar');
    const regBar = document.getElementById('sajuRegionChipsBar');

    if (state.viewMode === 'calendar') {
      if (catBar) catBar.style.display = 'none';
      if (regBar) regBar.style.display = 'none';
      return;
    }
    if (catBar) catBar.style.display = 'flex';
    if (regBar) regBar.style.display = 'flex';

    const isDanger = state.viewMode === 'danger';
    const byCat = isDanger ? (data.danger_by_category || {}) : (data.by_category || {});
    const totalCnt = isDanger ? Number(data.danger_count || 0) : Number(data.matched_count || 0);
    const regBreakdown = isDanger
      ? (Array.isArray(data.danger_region_breakdown) ? data.danger_region_breakdown : [])
      : (Array.isArray(data.region_breakdown) ? data.region_breakdown : []);

    const accent = isDanger ? '#dc2626' : '#1d4ed8';
    const accentBg = isDanger ? '#fef2f2' : '#eff6ff';

    if (catBar) {
      const catTabs = [
        { key: '전체', label: `전체 (${totalCnt.toLocaleString('ko-KR')}건)` },
        { key: '순수땅', label: `⛰️ 순수 땅(임야·토지·농지) (${Number(byCat['순수땅'] || 0).toLocaleString('ko-KR')})` },
        { key: '상가·공장', label: `🏭 상가·공장·창고 (${Number(byCat['상가·공장'] || 0).toLocaleString('ko-KR')})` },
        { key: '주거·기타', label: `🏠 아파트·빌라·오피스텔·주택 (${Number(byCat['주거·기타'] || 0).toLocaleString('ko-KR')})` },
      ];
      catBar.innerHTML = catTabs.map((ct) => {
        const act = state.catFilter === ct.key;
        return `<button type="button" class="saju-cat-tab" data-cat="${esc(ct.key)}" style="padding:6px 12px;border-radius:8px;border:1.5px solid ${act ? accent : '#cbd5e1'};background:${act ? accentBg : '#fff'};color:${act ? accent : '#334155'};font-size:12px;font-weight:700;cursor:pointer;">${esc(ct.label)}</button>`;
      }).join('');
      catBar.querySelectorAll('.saju-cat-tab').forEach((btn) => {
        btn.addEventListener('click', () => {
          state.catFilter = btn.dataset.cat || '전체';
          state.page = 1;
          renderFilterBars();
          renderTableSection();
        });
      });
    }

    if (regBar) {
      const chips = [
        { region: '전체', label: `전국 전체 (${totalCnt.toLocaleString('ko-KR')})` },
        ...regBreakdown.map((rb) => ({ region: rb.region, label: `${rb.region} (${rb.count})` })),
      ];
      regBar.innerHTML = chips.map((c) => {
        const act = state.regionChip === c.region;
        return `<button type="button" class="saju-reg-chip" data-reg="${esc(c.region)}" style="padding:4px 10px;border-radius:999px;border:1px solid ${act ? accent : '#cbd5e1'};background:${act ? accent : '#fff'};color:${act ? '#fff' : '#334155'};font-size:11.5px;font-weight:${act ? '700' : '600'};cursor:pointer;">${esc(c.label)}</button>`;
      }).join('');
      regBar.querySelectorAll('.saju-reg-chip').forEach((btn) => {
        btn.addEventListener('click', () => {
          state.regionChip = btn.dataset.reg || '전체';
          state.page = 1;
          renderFilterBars();
          renderTableSection();
        });
      });
    }
  }

  function getCapacityBadgeStyle(level) {
    if (level === 'danger') return 'background:#fef2f2;border:1px solid #fca5a5;color:#b91c1c;';
    if (level === 'warn') return 'background:#fffbeb;border:1px solid #fcd34d;color:#92400e;';
    if (level === 'conditional') return 'background:#eff6ff;border:1px solid #93c5fd;color:#1d4ed8;';
    return 'background:#ecfdf5;border:1px solid #86efac;color:#166534;';
  }

  function renderTableSection() {
    const wrap = document.getElementById('sajuTableDynamicWrap');
    if (!wrap || !state.lastMatch) return;

    if (state.viewMode === 'calendar') {
      renderCalendarSection(wrap);
      return;
    }

    const isDanger = state.viewMode === 'danger';
    const filtered = getFilteredAndSortedItems();
    const total = filtered.length;
    const totalPages = Math.max(1, Math.ceil(total / state.pageSize));
    if (state.page > totalPages) state.page = totalPages;
    const startIdx = (state.page - 1) * state.pageSize;
    const pageItems = filtered.slice(startIdx, startIdx + state.pageSize);

    const rowsHtml = pageItems.length ? pageItems.map((it, i) => {
      const rank = startIdx + i + 1;
      const coreScore = it.saju_core_score ?? it.saju_fit_score ?? 0;
      const rfd = it.rights_fit_detail || {};
      const capLevel = rfd.capacity_level || it.bid_verdict_level || (isDanger ? 'danger' : 'good');
      const capStyle = getCapacityBadgeStyle(capLevel);

      const roadColor = it.road_status === '접도(차량가능)'
        ? '#047857'
        : (it.road_status === '맹지' || it.road_status === '현황도로(사유지 주의)' ? '#dc2626' : '#64748b');

      const scoreBadge = isDanger
        ? `
          <span style="display:inline-block;margin-top:3px;padding:2px 7px;border-radius:999px;background:#fee2e2;color:#b91c1c;font-size:11px;font-weight:800;">위험 ${esc(it.saju_fit_score)}점</span>
          <div style="margin-top:3px;font-size:10.5px;color:#64748b;font-weight:700;">순수궁합 ${esc(coreScore)}점</div>
        `
        : `
          <span style="display:inline-block;margin-top:3px;padding:2px 8px;border-radius:999px;background:#eef2ff;color:#3730a3;font-size:11.5px;font-weight:800;">순수 ${esc(coreScore)}점</span>
        `;

      const dangerTagsHtml = (isDanger && Array.isArray(it.danger_tags) && it.danger_tags.length)
        ? `<div style="margin-top:4px;display:flex;gap:4px;flex-wrap:wrap;">${it.danger_tags.map((t) => `<span style="background:#fef2f2;border:1px solid #fca5a5;color:#b91c1c;padding:1px 6px;border-radius:4px;font-size:10.5px;font-weight:700;">🚨 ${esc(t)}</span>`).join('')}</div>`
        : '';

      const bd = it.score_breakdown || {};
      const breakdownChip = typeof bd.elem_score === 'number'
        ? `<span style="font-size:10.5px;color:#64748b;font-weight:600;">(오행 ${bd.elem_score} · 입지 ${bd.reg_score} · 지목 ${bd.jimok_bonus >= 0 ? '+' : ''}${bd.jimok_bonus} · 물상 +${bd.mulsang_bonus || 0}${bd.day_branch_adj ? ` · 일지 ${bd.day_branch_adj > 0 ? '+' : ''}${bd.day_branch_adj}` : ''})</span>`
        : '';

      const rightsBoxHtml = `
        <div style="margin-top:6px;padding:7px 9px;border-radius:8px;background:${isDanger ? '#fff5f5' : '#f8fafc'};border:1px solid ${isDanger ? '#fecaca' : '#e2e8f0'};font-size:11.3px;line-height:1.5;color:#334155;">
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin-bottom:3px;">
            <span style="display:inline-block;padding:2px 7px;border-radius:5px;font-size:11px;font-weight:800;${capStyle}">${esc(it.bid_verdict || rfd.can_handle_special || '권리 확인')}</span>
            ${breakdownChip}
          </div>
          ${rfd.saju_capacity_verdict ? `<div style="color:#1e293b;margin-bottom:2px;"><strong>🧭 사주 감당력:</strong> ${esc(rfd.saju_capacity_verdict)}</div>` : ''}
          ${rfd.legal_points ? `<div style="color:#0f172a;margin-bottom:2px;"><strong>⚖️ 적용 법률:</strong> ${esc(rfd.legal_points)}</div>` : ''}
          ${rfd.field_check_tip ? `<div style="color:#475569;"><strong>🔎 임장 포인트:</strong> ${esc(rfd.field_check_tip)}</div>` : ''}
        </div>
      `;

      return `
        <tr class="saju-prop-row" data-prop-id="${it.id}" style="cursor:pointer;border-bottom:1px solid #e2e8f0;vertical-align:top;${isDanger ? 'background:#fffafa;' : ''}">
          <td style="padding:10px 6px;text-align:center;font-weight:800;color:${isDanger ? '#b91c1c' : (rank <= 10 ? '#1d4ed8' : '#334155')};">
            <div style="font-size:12.5px;">${isDanger ? `위험${rank}` : `${rank}위`}</div>
            ${scoreBadge}
          </td>
          <td style="padding:10px 6px;width:108px;">
            ${renderThumbHtml(it)}
            ${it.sale_date ? (() => {
              const bds = it.bid_day_saju || null;
              const bst = bds ? (CAL_GRADE_STYLE[bds.day_grade] || CAL_GRADE_STYLE.normal) : null;
              const sd10 = String(it.sale_date || '').slice(0, 10);
              return `
                <div style="margin-top:4px;font-size:10.5px;font-weight:700;color:#475569;text-align:center;">📅 ${esc(sd10)}</div>
                ${bds ? `
                  <div style="margin-top:3px;text-align:center;">
                    <span style="display:inline-block;padding:1px 5px;border-radius:999px;background:${bst.pillBg};color:${bst.pillFg};font-size:9.8px;font-weight:800;">${esc(bds.day_pill_short)}</span>
                  </div>
                  <button type="button" class="saju-row-cal-jump saju-ext-link" data-date="${esc(sd10)}" data-src="${esc(it.source || '')}" style="margin-top:3px;width:100%;padding:2px 4px;border-radius:5px;border:1px solid #93c5fd;background:#eff6ff;color:#1d4ed8;font-size:9.8px;font-weight:800;cursor:pointer;font-family:inherit;" title="이 물건의 매각기일(${esc(sd10)}) 기준 낙찰→잔금·소유권이전 사주 길일 달력 보기">소유권이전 일정 ↗</button>
                ` : ''}
              `;
            })() : ''}
          </td>
          <td style="padding:10px 8px;">
            <div style="font-weight:800;color:#0f172a;font-size:13px;">${esc(it.case_number)}</div>
            <div style="font-size:11.5px;color:#334155;margin-top:2px;line-height:1.45;">
              <strong>${esc(it.detailed_type || it.property_type || '기타')}</strong>
              ${it.jimok ? `<br/><span style="display:inline-block;margin-top:2px;background:#f0fdf4;color:#166534;padding:1px 6px;border-radius:4px;font-weight:700;font-size:11px;">지목: ${esc(it.jimok)}</span>` : ''}
              ${it.is_share ? ' <span style="display:inline-block;margin-top:2px;background:#fee2e2;color:#b91c1c;padding:1px 6px;border-radius:4px;font-weight:800;font-size:11px;">공유지분</span>' : ''}
            </div>
            <div style="margin-top:5px;display:flex;gap:4px;flex-wrap:wrap;">
              ${(it.saju_elements || []).map((el) => {
                const st = ELEM_COLORS[el] || { bg: '#f1f5f9', fg: '#334155' };
                return `<span style="background:${st.bg};color:${st.fg};padding:1px 6px;border-radius:4px;font-size:10.8px;font-weight:700;">${esc(el)}</span>`;
              }).join('')}
              <span style="background:#f1f5f9;color:#475569;padding:1px 6px;border-radius:4px;font-size:10.5px;font-weight:600;">${esc(it.source || '')}</span>
            </div>
          </td>
          <td style="padding:10px 8px;">
            <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;flex-wrap:wrap;">
              <div style="font-weight:800;color:#0f172a;font-size:13.2px;line-height:1.4;">${esc(it.address || it.title || '-')}</div>
              <div style="display:inline-flex;gap:4px;flex-shrink:0;">
                <a class="saju-ext-link" href="/api/properties/${it.id}/disco-redirect" target="_blank" rel="noopener noreferrer" style="padding:3px 8px;border-radius:5px;border:1px solid #86efac;background:#f0fdf4;color:#15803d;font-size:11px;font-weight:700;text-decoration:none;">디스코 ↗</a>
                <button type="button" class="saju-ext-link" onclick="event.stopPropagation(); if (window.openLandUseModal) window.openLandUseModal(${it.id});" style="padding:3px 8px;border-radius:5px;border:1px solid #93c5fd;background:#eff6ff;color:#1d4ed8;font-size:11px;font-weight:700;cursor:pointer;font-family:inherit;">토지이음</button>
              </div>
            </div>
            <div style="font-size:11.5px;color:${isDanger ? '#991b1b' : '#0369a1'};font-weight:700;margin-top:3px;">
              🗺️ ${esc(it.saju_region_elem || '')} · 토지 ${esc(fmtPyeong(it.land_area_m2))}${it.building_area_m2 ? ` / 건물 ${esc(fmtPyeong(it.building_area_m2))}` : ''}
            </div>
            ${dangerTagsHtml}
            <div style="font-size:11.5px;color:${isDanger ? '#7f1d1d' : '#334155'};margin-top:3px;">${(it.saju_reasons || []).map((r) => `• ${esc(r)}`).join(' ')}</div>
            ${rightsBoxHtml}
          </td>
          <td style="padding:10px 8px;text-align:right;white-space:nowrap;">
            <div style="font-size:11px;color:#64748b;">감 ${esc(fmtWon(it.appraisal_price))}</div>
            <div style="font-size:14.2px;font-weight:800;color:${isDanger ? '#b91c1c' : '#1d4ed8'};margin:2px 0;">최 ${esc(fmtWon(it.min_price))}</div>
            <div style="font-size:11px;color:#475569;">${it.discount_pct && it.discount_pct < 100 ? `${it.discount_pct}% · ` : ''}유찰 ${Number(it.fail_count || 0)}회</div>
            <div style="margin-top:6px;">
              <span class="grade-badge grade-${esc(it.signal_grade === '미분석' ? 'U' : (it.signal_grade || 'U'))}">${it.signal_grade === '미분석' ? '미분석' : `${esc(it.signal_grade)}등급`}</span>
            </div>
            <div style="font-size:10.8px;color:${roadColor};font-weight:700;margin-top:4px;">${esc(it.road_status || '정보 미기재')}</div>
            <div style="font-size:10.8px;color:#2563eb;font-weight:700;margin-top:4px;">상세 검증 ↗</div>
          </td>
        </tr>
      `;
    }).join('') : `<tr><td colspan="5" style="padding:26px;text-align:center;color:#64748b;">선택한 필터 조건에 해당하는 매물이 없습니다.</td></tr>`;

    const pageBtns = [];
    const winStart = Math.max(1, state.page - 3);
    const winEnd = Math.min(totalPages, state.page + 3);
    const pgAccent = isDanger ? '#dc2626' : '#2563eb';
    for (let p = winStart; p <= winEnd; p++) {
      const act = p === state.page;
      pageBtns.push(
        `<button type="button" class="saju-pg-btn" data-page="${p}" style="padding:5px 10px;border-radius:6px;border:1px solid ${act ? pgAccent : '#cbd5e1'};background:${act ? pgAccent : '#fff'};color:${act ? '#fff' : '#1e293b'};font-weight:700;font-size:12px;cursor:pointer;">${p}</button>`
      );
    }

    const sortDefs = [
      { metric: 'price', label: '최저가', first: 'price_asc', second: 'price_desc' },
      { metric: 'appraisal', label: '감정가', first: 'appraisal_asc', second: 'appraisal_desc' },
      { metric: 'discount', label: '할인율', first: 'discount_desc', second: 'discount_asc' },
      { metric: 'sale_date', label: '매각일', first: 'sale_date_asc', second: 'sale_date_desc' },
      { metric: 'fail', label: '유찰', first: 'fail_desc', second: 'fail_asc' },
      { metric: 'area', label: '면적', first: 'area_desc', second: 'area_asc' },
    ];
    const baseListForCounts = getActiveSourceList().filter(
      (it) => (state.catFilter === '전체' || it.cat_group === state.catFilter) &&
              (state.regionChip === '전체' || it.region === state.regionChip)
    );
    const shareCnt = baseListForCounts.filter(isShareProp).length;
    const allExcOn = SAJU_SPECIAL_RIGHT_CHIPS.every((c) => state.excludedRights.has(c.key));

    wrap.innerHTML = `
      <!-- Share 3-Way Toggle + Individual Special-Rights Exclusion Chips -->
      <div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;padding:9px 12px;margin-bottom:10px;display:flex;flex-direction:column;gap:7px;">
        <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;">
          <div style="display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap;">
            <span style="font-size:11.5px;font-weight:800;color:#334155;">지분 필터:</span>
            <div style="display:inline-flex;gap:2px;background:#e2e8f0;padding:2px;border-radius:8px;">
              <button type="button" data-saju-share="all" style="padding:4px 9px;border:none;border-radius:6px;font-size:11.5px;font-weight:700;cursor:pointer;background:${state.shareFilter === 'all' ? '#0f172a' : 'transparent'};color:${state.shareFilter === 'all' ? '#fff' : '#334155'};">전체 (${baseListForCounts.length.toLocaleString('ko-KR')})</button>
              <button type="button" data-saju-share="exclude_share" style="padding:4px 9px;border:none;border-radius:6px;font-size:11.5px;font-weight:700;cursor:pointer;background:${state.shareFilter === 'exclude_share' ? '#2563eb' : 'transparent'};color:${state.shareFilter === 'exclude_share' ? '#fff' : '#334155'};">🚫 지분제외 (${(baseListForCounts.length - shareCnt).toLocaleString('ko-KR')})</button>
              <button type="button" data-saju-share="share_only" style="padding:4px 9px;border:none;border-radius:6px;font-size:11.5px;font-weight:700;cursor:pointer;background:${state.shareFilter === 'share_only' ? '#dc2626' : 'transparent'};color:${state.shareFilter === 'share_only' ? '#fff' : '#334155'};">🔴 지분만 (${shareCnt.toLocaleString('ko-KR')})</button>
            </div>
          </div>
          <div style="display:inline-flex;align-items:center;gap:5px;">
            <button type="button" id="btnSajuExcAllRights" style="padding:3px 9px;border-radius:6px;border:1px solid ${allExcOn ? '#dc2626' : '#cbd5e1'};background:${allExcOn ? '#dc2626' : '#fff'};color:${allExcOn ? '#fff' : '#475569'};font-size:11.2px;font-weight:700;cursor:pointer;">${allExcOn ? '특수권리 전체제외 해제' : '특수권리 전체제외'}</button>
            ${(state.excludedRights.size > 0 || state.shareFilter !== 'all') ? '<button type="button" id="btnSajuResetSubFilters" style="padding:3px 9px;border-radius:6px;border:1px solid #cbd5e1;background:#fff;color:#475569;font-size:11.2px;font-weight:700;cursor:pointer;">필터 초기화</button>' : ''}
          </div>
        </div>
        <div style="display:flex;align-items:center;gap:5px;flex-wrap:wrap;">
          <span style="font-size:11.3px;font-weight:800;color:#475569;">특수권리 개별 제외:</span>
          ${SAJU_SPECIAL_RIGHT_CHIPS.map((c) => {
            const isExc = state.excludedRights.has(c.key);
            const cnt = baseListForCounts.filter(c.match).length;
            return `<button type="button" data-saju-exc-right="${esc(c.key)}" style="padding:3px 8px;border-radius:999px;border:1px solid ${isExc ? '#ef4444' : '#cbd5e1'};background:${isExc ? '#fee2e2' : '#fff'};color:${isExc ? '#b91c1c' : '#334155'};font-size:11.2px;font-weight:${isExc ? '800' : '600'};cursor:pointer;" title="클릭 시 [${esc(c.label)}] 물건을 제외/복원합니다">${isExc ? '🚫 ' : ''}${esc(c.label)} <span style="opacity:0.7;">${cnt}</span></button>`;
          }).join('')}
        </div>
      </div>

      <!-- Result Count + 3-State Bidirectional Arrow Sort Bar (ALL Metrics!) -->
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px;font-size:12.5px;color:#475569;">
        <span>${isDanger ? '🚨 사면 큰일 나는 경고 매물' : '✅ 순수 사주궁합 맞춤 매물'}: <strong style="color:${isDanger ? '#b91c1c' : '#0f172a'};">${total.toLocaleString('ko-KR')}건</strong> 중 ${total ? `${startIdx + 1}~${Math.min(total, startIdx + state.pageSize)}번` : '0건'} (${state.page} / ${totalPages}페이지)</span>
        <div id="sajuSortTabs" style="display:inline-flex;align-items:center;gap:4px;flex-wrap:wrap;" role="group" aria-label="사주 매물 정렬 (클릭 시 오름차순→내림차순→원래대로)">
          <button type="button" data-saju-sort-reset="1" style="padding:5px 9px;border-radius:7px;border:1px solid ${state.sortBy === 'fit_desc' ? '#1d4ed8' : '#cbd5e1'};background:${state.sortBy === 'fit_desc' ? '#eff6ff' : '#fff'};color:${state.sortBy === 'fit_desc' ? '#1d4ed8' : '#475569'};font-size:11.8px;font-weight:700;cursor:pointer;">${isDanger ? '위험도순' : '사주궁합순'}</button>
          ${sortDefs.map((sd) => {
            const isFirst = state.sortBy === sd.first;
            const isSecond = state.sortBy === sd.second;
            const act = isFirst || isSecond;
            const arrow = isFirst
              ? (sd.first.endsWith('_asc') ? '↑' : '↓')
              : (isSecond ? (sd.second.endsWith('_asc') ? '↑' : '↓') : '↕');
            return `<button type="button" data-saju-sort-metric="${sd.metric}" data-first="${sd.first}" data-second="${sd.second}" style="padding:5px 9px;border-radius:7px;border:1px solid ${act ? '#1d4ed8' : '#cbd5e1'};background:${act ? '#eff6ff' : '#fff'};color:${act ? '#1d4ed8' : '#334155'};font-size:11.8px;font-weight:${act ? '800' : '700'};cursor:pointer;display:inline-flex;align-items:center;gap:3px;" title="클릭: ${sd.label} ${sd.first.endsWith('_asc') ? '낮은/임박순 ↑ → 높은/늦은순 ↓' : '높은/많은순 ↓ → 낮은/적은순 ↑'} → 원래대로">${sd.label} <span style="font-size:11px;font-weight:800;">${arrow}</span></button>`;
          }).join('')}
        </div>
      </div>

      <div style="overflow-x:auto;">
        <table style="width:100%;border-collapse:collapse;font-size:12.5px;">
          <thead>
            <tr style="background:${isDanger ? '#fef2f2' : '#f8fafc'};color:${isDanger ? '#991b1b' : '#475569'};text-align:left;border-bottom:2px solid ${isDanger ? '#fca5a5' : '#cbd5e1'};">
              <th style="padding:8px 6px;text-align:center;width:82px;">${isDanger ? '위험·궁합' : '순수궁합'}</th>
              <th style="padding:8px 6px;text-align:center;width:102px;">사진 · 기일</th>
              <th style="padding:8px;width:185px;">사건 · 지목 · 세부유형</th>
              <th style="padding:8px;">소재지 · 사주궁합 · 지분/특수권리 해결력 · 적용 법률</th>
              <th style="padding:8px;text-align:right;width:136px;">가격 · 등급·접도</th>
            </tr>
          </thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      </div>

      ${totalPages > 1 ? `
        <div style="display:flex;justify-content:center;align-items:center;gap:6px;margin-top:14px;flex-wrap:wrap;">
          <button type="button" class="saju-pg-btn" data-page="${Math.max(1, state.page - 1)}" ${state.page <= 1 ? 'disabled' : ''} style="padding:5px 11px;border-radius:6px;border:1px solid #cbd5e1;background:#fff;font-size:12px;cursor:pointer;">← 이전</button>
          ${winStart > 1 ? '<button type="button" class="saju-pg-btn" data-page="1" style="padding:5px 9px;border-radius:6px;border:1px solid #cbd5e1;background:#fff;font-size:12px;cursor:pointer;">1</button><span style="color:#94a3b8;">…</span>' : ''}
          ${pageBtns.join('')}
          ${winEnd < totalPages ? `<span style="color:#94a3b8;">…</span><button type="button" class="saju-pg-btn" data-page="${totalPages}" style="padding:5px 9px;border-radius:6px;border:1px solid #cbd5e1;background:#fff;font-size:12px;cursor:pointer;">${totalPages}</button>` : ''}
          <button type="button" class="saju-pg-btn" data-page="${Math.min(totalPages, state.page + 1)}" ${state.page >= totalPages ? 'disabled' : ''} style="padding:5px 11px;border-radius:6px;border:1px solid #cbd5e1;background:#fff;font-size:12px;cursor:pointer;">다음 →</button>
        </div>
      ` : ''}
    `;

    wrap.querySelectorAll('[data-saju-share]').forEach((b) => {
      b.addEventListener('click', () => {
        state.shareFilter = b.dataset.sajuShare || 'all';
        state.page = 1;
        renderTableSection();
      });
    });
    wrap.querySelectorAll('[data-saju-exc-right]').forEach((b) => {
      b.addEventListener('click', () => {
        const k = b.dataset.sajuExcRight;
        if (!k) return;
        if (state.excludedRights.has(k)) state.excludedRights.delete(k);
        else state.excludedRights.add(k);
        state.page = 1;
        renderTableSection();
      });
    });
    wrap.querySelector('#btnSajuExcAllRights')?.addEventListener('click', () => {
      const allOn = SAJU_SPECIAL_RIGHT_CHIPS.every((c) => state.excludedRights.has(c.key));
      if (allOn) state.excludedRights.clear();
      else SAJU_SPECIAL_RIGHT_CHIPS.forEach((c) => state.excludedRights.add(c.key));
      state.page = 1;
      renderTableSection();
    });
    wrap.querySelector('#btnSajuResetSubFilters')?.addEventListener('click', () => {
      state.shareFilter = 'all';
      state.excludedRights.clear();
      state.page = 1;
      renderTableSection();
    });
    wrap.querySelector('[data-saju-sort-reset]')?.addEventListener('click', () => {
      state.sortBy = 'fit_desc';
      state.page = 1;
      renderTableSection();
    });
    wrap.querySelectorAll('[data-saju-sort-metric]').forEach((b) => {
      b.addEventListener('click', () => {
        const firstKey = b.dataset.first || 'fit_desc';
        const secondKey = b.dataset.second || 'fit_desc';
        if (state.sortBy !== firstKey && state.sortBy !== secondKey) {
          state.sortBy = firstKey;       // 1st click: primary direction
        } else if (state.sortBy === firstKey) {
          state.sortBy = secondKey;      // 2nd click: opposite direction
        } else {
          state.sortBy = 'fit_desc';     // 3rd click: back to default (원래대로)
        }
        state.page = 1;
        renderTableSection();
      });
    });
    wrap.querySelectorAll('.saju-pg-btn').forEach((b) => {
      b.addEventListener('click', () => {
        const targetP = Number(b.dataset.page);
        if (targetP && targetP !== state.page) {
          state.page = targetP;
          renderTableSection();
          wrap.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }
      });
    });
    wrap.querySelectorAll('.saju-ext-link').forEach((a) => {
      a.addEventListener('click', (ev) => ev.stopPropagation());
    });
    wrap.querySelectorAll('.saju-row-cal-jump').forEach((btn) => {
      btn.addEventListener('click', (ev) => {
        ev.stopPropagation();
        jumpToCalendarDate(btn.dataset.date || '', btn.dataset.src || '');
      });
    });
    wrap.querySelectorAll('.saju-prop-row').forEach((tr) => {
      tr.addEventListener('click', () => {
        const pid = Number(tr.dataset.propId);
        if (pid && typeof global.openPropertyDetailById === 'function') {
          global.openPropertyDetailById(pid);
        }
      });
    });
  }

  // ==================== 📅 사주 경공매 길일·흉일 & 소유권이전 달력 (항상 최상단 노출!) ====================
  function getCalendarTargetEl() {
    return document.getElementById('sajuStandaloneCalendarWrap') || document.getElementById('sajuTableDynamicWrap');
  }

  function getCalendarCacheKey(y, m) {
    const q = state.lastQuery || {};
    return `${y}-${String(m).padStart(2, '0')}|${q.calendar || ''}|${q.birth_date || ''}|${q.birth_time || ''}|${q.gender || ''}|${q.region || ''}|${q.max_price || ''}`;
  }

  async function jumpToCalendarDate(dateStr, sourceStr) {
    const clean = String(dateStr || '').trim().slice(0, 10);
    if (!/^\d{4}-\d{2}-\d{2}$/.test(clean)) return;
    if (!state.lastMatch && !state.loading) {
      const inp = document.getElementById('sajuBirthInput');
      if (inp && inp.value.trim()) {
        await runMatch();
      }
    }
    const yy = Number(clean.slice(0, 4));
    const mm = Number(clean.slice(5, 7));
    if (String(sourceStr || '').includes('온비드') || String(sourceStr || '').includes('공매')) {
      state.calTimelineMode = 'onbid';
    } else if (sourceStr) {
      state.calTimelineMode = 'court';
    }
    state.selectedCalDate = clean;
    state.calDaySourceFilter = '전체';
    await loadCalendarMonth(yy, mm, { keepSelectedDate: true });
    const panel = document.getElementById('sajuCalDayDetailPanel') || document.getElementById('sajuStandaloneCalendarCard');
    if (panel) panel.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  async function loadCalendarMonth(year, month, opts) {
    state.calYear = year;
    state.calMonth = month;
    const key = getCalendarCacheKey(year, month);
    const wrap = getCalendarTargetEl();
    const keepSel = Boolean(opts && opts.keepSelectedDate);

    if (state.calCache[key]) {
      if (!keepSel) pickDefaultSelectedDay(state.calCache[key]);
      if (wrap) renderCalendarSection(wrap);
      return;
    }

    const q = state.lastQuery || {};
    if (!q.birth_date && !q.birth_input) {
      state.calError = '먼저 상단에서 생년월일시와 성별을 입력해 사주를 분석해 주세요.';
      if (wrap) renderCalendarSection(wrap);
      return;
    }

    state.calLoading = true;
    state.calError = '';
    if (wrap) renderCalendarSection(wrap);

    try {
      const resp = await fetch('/api/saju/auction-calendar', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          birth_input: q.birth_input || '',
          calendar: q.calendar || state.calendar,
          gender: q.gender || state.gender,
          birth_date: q.birth_date || null,
          birth_time: q.birth_time || null,
          unknown_time: Boolean(q.unknown_time),
          year: year,
          month: month,
          region: q.region && q.region !== '전체' ? q.region : null,
          max_price: q.max_price || null,
        }),
      });
      const calData = await resp.json();
      if (!resp.ok || !calData.ok) {
        state.calError = calData.message || calData.detail || '사주 경공매 달력을 불러오지 못했습니다.';
      } else {
        state.calCache[key] = calData;
        if (!keepSel) pickDefaultSelectedDay(calData);
      }
    } catch (err) {
      state.calError = `달력 조회 오류: ${err.message}`;
    } finally {
      state.calLoading = false;
      const curWrap = getCalendarTargetEl();
      if (curWrap) {
        renderCalendarSection(curWrap);
      }
    }
  }

  function pickDefaultSelectedDay(calData) {
    const days = Array.isArray(calData?.days) ? calData.days : [];
    if (!days.length) {
      state.selectedCalDate = '';
      return;
    }
    if (state.selectedCalDate && days.some((d) => d.date === state.selectedCalDate)) {
      return;
    }
    const bestWithItems = days.find((d) => d.day_grade === 'best_bid' && d.total_count > 0);
    const anyWithItems = days.find((d) => d.total_count > 0);
    const firstBest = days.find((d) => d.day_grade === 'best_bid');
    state.selectedCalDate = (bestWithItems || anyWithItems || firstBest || days[0]).date;
    state.calDaySourceFilter = '전체';
  }

  function getActionBadgeStyle(level) {
    if (level === 'best') return 'background:#dcfce7;border:1.5px solid #4ade80;color:#14532d;';
    if (level === 'good') return 'background:#dbeafe;border:1.5px solid #60a5fa;color:#1e3a8a;';
    if (level === 'avoid') return 'background:#fee2e2;border:1.5px solid #f87171;color:#991b1b;';
    return 'background:#fef9c3;border:1.5px solid #fde047;color:#854d0e;';
  }

  function renderPostBidTimelineHtml(dayObj) {
    const tl = dayObj && dayObj.post_bid_timeline;
    if (!tl) return '';
    const isOnbid = state.calTimelineMode === 'onbid';
    const data = isOnbid ? (tl.onbid || {}) : (tl.court || {});
    const steps = Array.isArray(data.steps) ? data.steps : [];
    const bestTransfer = Array.isArray(data.best_transfer_days) ? data.best_transfer_days : [];
    const avoidTransfer = Array.isArray(data.avoid_transfer_days) ? data.avoid_transfer_days : [];
    const extraDays = isOnbid
      ? (Array.isArray(data.best_contract_days) ? data.best_contract_days : [])
      : (Array.isArray(data.eviction_best_days) ? data.eviction_best_days : []);

    const stepsHtml = steps.map((s, idx) => {
      const st = CAL_GRADE_STYLE[s.day_grade] || CAL_GRADE_STYLE.normal;
      return `
        <div style="flex:1 1 180px;background:#ffffff;border:1.5px solid ${st.cellBorder};border-radius:10px;padding:9px 11px;position:relative;">
          <div style="font-size:11px;font-weight:800;color:#475569;margin-bottom:4px;">${esc(s.label)}</div>
          <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap;margin-bottom:3px;">
            <strong style="font-size:13.5px;color:#0f172a;">${esc(s.date)} (${esc(s.weekday_kr)})</strong>
            <span style="padding:1.5px 7px;border-radius:999px;background:${st.pillBg};color:${st.pillFg};font-size:10.3px;font-weight:800;">${esc(s.day_pill_short)}</span>
          </div>
          <div style="font-size:11.2px;color:#334155;font-weight:700;">일진 ${esc(s.ganzhi)}(${esc(s.ganzhi_kr)}) ${s.lunar_date ? `· ${esc(s.lunar_date)}` : ''}</div>
          <div style="font-size:10.8px;color:#64748b;margin-top:2px;">${esc(s.legal_basis)}</div>
        </div>
        ${idx < steps.length - 1 ? '<div style="display:flex;align-items:center;color:#94a3b8;font-weight:800;font-size:16px;">→</div>' : ''}
      `;
    }).join('');

    const windowLabel = isOnbid
      ? `3천만 미만 ~${esc(data.transfer_window_small_end || '')} / 3천만 이상 ~${esc(data.transfer_window_large_end || '')}`
      : `${esc(data.payment_window_start || '')} ~ ${esc(data.payment_window_end || '')} (확정 후 약 1개월 평일)`;

    const transferCardsHtml = bestTransfer.length ? bestTransfer.map((td, idx) => {
      const isTop = idx === 0;
      const st = CAL_GRADE_STYLE[td.day_grade] || CAL_GRADE_STYLE.good_transfer;
      return `
        <div style="background:${isTop ? '#eff6ff' : '#ffffff'};border:${isTop ? '2px solid #2563eb' : '1.5px solid #bfdbfe'};border-radius:10px;padding:9px 11px;">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:4px;margin-bottom:4px;">
            <span style="font-size:11px;font-weight:800;color:${isTop ? '#1d4ed8' : '#334155'};">${isTop ? '🏆 1순위 최적 이전일' : `${idx + 1}순위 추천 이전일`}</span>
            <span style="padding:1px 6px;border-radius:999px;background:${st.pillBg};color:${st.pillFg};font-size:9.8px;font-weight:800;">${esc(td.day_pill_short)}</span>
          </div>
          <div style="font-size:14px;font-weight:800;color:#0f172a;">${esc(td.date)} (${esc(td.weekday_kr)})</div>
          <div style="font-size:11.5px;font-weight:700;color:#1e40af;margin:2px 0;">일진 ${esc(td.ganzhi)}(${esc(td.ganzhi_kr)}) ${td.lunar_date ? `· ${esc(td.lunar_date)}` : ''}</div>
          <div style="font-size:10.8px;color:#475569;line-height:1.4;">${esc(td.legal_basis)}</div>
        </div>
      `;
    }).join('') : `<div style="font-size:12px;color:#64748b;">해당 기간 평일 길일 없음</div>`;

    const avoidHtml = avoidTransfer.length ? avoidTransfer.map((ad) =>
      `<span style="display:inline-flex;align-items:center;gap:4px;padding:3px 8px;border-radius:999px;background:#fef2f2;border:1px solid #fca5a5;color:#991b1b;font-size:11px;font-weight:700;">🚫 ${esc(ad.date)}(${esc(ad.weekday_kr)}·${esc(ad.ganzhi)} ${esc(ad.ganzhi_kr)})</span>`
    ).join('') : `<span style="font-size:11.5px;color:#15803d;font-weight:700;">이 대금지급 기간 평일 중 강한 흉일 없음</span>`;

    const extraLabel = isOnbid
      ? `📝 공매 계약 체결 추천 길일 (~${esc(data.contract_window_end || '')})`
      : '🤝 잔금 후 명도 협의 · 인도명령 접수 추천 귀인일';
    const extraHtml = extraDays.map((ed) =>
      `<span style="display:inline-flex;align-items:center;gap:4px;padding:3px 8px;border-radius:999px;background:#f0fdf4;border:1px solid #86efac;color:#166534;font-size:11px;font-weight:700;">✨ ${esc(ed.date)}(${esc(ed.weekday_kr)}·${esc(ed.ganzhi)} ${esc(ed.ganzhi_kr)})</span>`
    ).join('');

    return `
      <div style="background:linear-gradient(135deg,#f8fafc 0%,#eff6ff 100%);border-bottom:1.5px solid #cbd5e1;padding:14px 16px;">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px;">
          <div>
            <strong style="font-size:13.8px;color:#0f172a;">🔑 ${esc(dayObj.date)}(${esc(dayObj.weekday_kr)})에 낙찰받으면? — 경공매 기일 · 잔금납부 · 소유권이전 사주 일정</strong>
            <div style="font-size:11.3px;color:#475569;margin-top:2px;">${esc(data.payment_window_note || '')}</div>
          </div>
          <div style="display:inline-flex;gap:4px;background:#e2e8f0;padding:3px;border-radius:8px;">
            <button type="button" class="saju-tl-mode-btn" data-tl-mode="court" style="padding:5px 11px;border:none;border-radius:6px;font-size:11.5px;font-weight:800;cursor:pointer;background:${!isOnbid ? '#1e3a8a' : 'transparent'};color:${!isOnbid ? '#fff' : '#334155'};">⚖️ 대법원 경매 기준</button>
            <button type="button" class="saju-tl-mode-btn" data-tl-mode="onbid" style="padding:5px 11px;border:none;border-radius:6px;font-size:11.5px;font-weight:800;cursor:pointer;background:${isOnbid ? '#0f766e' : 'transparent'};color:${isOnbid ? '#fff' : '#334155'};">🏛️ 온비드 공매 기준</button>
          </div>
        </div>

        <!-- Statutory 3-Step Flow -->
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:stretch;margin-bottom:12px;">
          ${stepsHtml}
        </div>

        <!-- Optimal Ownership Transfer & Final Payment Days -->
        <div style="background:#ffffff;border:1.5px solid #93c5fd;border-radius:10px;padding:11px 13px;margin-bottom:9px;">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;margin-bottom:8px;">
            <strong style="font-size:12.8px;color:#1e3a8a;">🏛️ 잔금납부 · 소유권이전등기 최적 길일 TOP 4 (평일 등기소·은행 영업일)</strong>
            <span style="font-size:11px;font-weight:700;color:#475569;background:#f1f5f9;padding:2px 8px;border-radius:999px;">법정 납부기간: ${windowLabel}</span>
          </div>
          <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(195px,1fr));gap:8px;">
            ${transferCardsHtml}
          </div>
          <div style="margin-top:9px;padding-top:8px;border-top:1px dashed #cbd5e1;display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
            <span style="font-size:11.3px;font-weight:800;color:#991b1b;">⚠️ 이 기간 중 잔금·소유권이전 피해야 할 흉일:</span>
            ${avoidHtml}
          </div>
          ${extraDays.length ? `
            <div style="margin-top:7px;display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
              <span style="font-size:11.3px;font-weight:800;color:#166534;">${extraLabel}:</span>
              ${extraHtml}
              ${!isOnbid && data.eviction_note ? `<span style="font-size:10.8px;color:#64748b;">(${esc(data.eviction_note)})</span>` : ''}
            </div>
          ` : ''}
        </div>
      </div>
    `;
  }

  function renderCalendarDayDetail(dayObj) {
    if (!dayObj) {
      return `<div style="padding:18px;text-align:center;color:#64748b;font-size:12.5px;">달력에서 날짜를 클릭하면 그날의 사주 일진 해설, 낙찰 시 소유권이전 길일 타임라인, 실제 경공매 매각기일 매물이 표시됩니다.</div>`;
    }
    const st = CAL_GRADE_STYLE[dayObj.day_grade] || CAL_GRADE_STYLE.normal;
    const allItems = Array.isArray(dayObj.items) ? dayObj.items : [];
    let filteredItems = state.calDaySourceFilter === '전체'
      ? allItems
      : allItems.filter((it) => {
          const src = String(it.source || '');
          if (state.calDaySourceFilter === '경매') return src === '대법원경매';
          if (state.calDaySourceFilter === '공매') return src === '온비드공매';
          if (state.calDaySourceFilter === '파산') return src.includes('파산');
          return true;
        });
    if (state.calExcludeShare) {
      filteredItems = filteredItems.filter((it) => !isShareProp(it));
    }

    const tagsHtml = (dayObj.saju_tags || []).map((t) =>
      `<span style="background:#ffffff;border:1px solid ${st.bannerBorder};color:${st.bannerFg};padding:2px 8px;border-radius:999px;font-size:11px;font-weight:700;">${esc(t)}</span>`
    ).join('');

    const am = dayObj.action_matrix || {};
    const amEntries = [
      { key: 'bid', icon: '⚖️', label: '입찰·낙찰', obj: am.bid },
      { key: 'contract', icon: '📝', label: '계약 체결', obj: am.contract },
      { key: 'transfer', icon: '🏛️', label: '잔금·소유권이전', obj: am.transfer },
      { key: 'field', icon: '🔎', label: '임장·명도협의', obj: am.field },
    ].filter((x) => x.obj);

    const actionMatrixHtml = amEntries.length ? `
      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:8px;margin-top:10px;">
        ${amEntries.map((x) => `
          <div style="border-radius:8px;padding:7px 10px;${getActionBadgeStyle(x.obj.level)}">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:4px;margin-bottom:2px;">
              <span style="font-size:11.3px;font-weight:800;">${x.icon} ${x.label}</span>
              <strong style="font-size:11.5px;">${esc(x.obj.status)}</strong>
            </div>
            <div style="font-size:10.7px;opacity:0.9;line-height:1.35;">${esc(x.obj.note)}</div>
          </div>
        `).join('')}
      </div>
    ` : '';

    const srcTabs = [
      { key: '전체', label: `전체 (총 ${Number(dayObj.total_count || 0).toLocaleString('ko-KR')}건 중 사주상위 ${allItems.length}건)` },
      { key: '경매', label: `⚖️ 대법원 경매 (${Number(dayObj.court_count || 0).toLocaleString('ko-KR')})` },
      { key: '공매', label: `🏛️ 온비드 공매 (${Number(dayObj.onbid_count || 0).toLocaleString('ko-KR')})` },
      { key: '파산', label: `📑 파산재산 (${Number(dayObj.bankruptcy_count || 0).toLocaleString('ko-KR')})` },
    ];

    const listHtml = filteredItems.length ? filteredItems.map((it, idx) => {
      const rfd = it.rights_fit_detail || {};
      const capStyle = getCapacityBadgeStyle(rfd.capacity_level || it.bid_verdict_level || 'good');
      return `
        <div class="saju-cal-prop-card" data-prop-id="${it.id}" style="display:flex;gap:12px;align-items:flex-start;padding:11px 12px;border:1px solid #e2e8f0;border-radius:10px;background:#ffffff;cursor:pointer;transition:border-color 0.15s;">
          ${renderThumbHtml(it)}
          <div style="flex:1;min-width:0;">
            <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;flex-wrap:wrap;">
              <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                <span style="font-weight:800;color:#1d4ed8;font-size:12px;">#${idx + 1}</span>
                <span style="padding:2px 7px;border-radius:999px;background:#eef2ff;color:#3730a3;font-size:11px;font-weight:800;">순수궁합 ${esc(it.saju_core_score)}점</span>
                <span style="padding:1px 6px;border-radius:4px;background:#f1f5f9;color:#334155;font-size:10.8px;font-weight:700;">${esc(it.source)}</span>
                <strong style="font-size:12.5px;color:#0f172a;">${esc(it.case_number)}</strong>
                ${it.jimok ? `<span style="background:#f0fdf4;color:#166534;padding:1px 5px;border-radius:4px;font-size:10.8px;font-weight:700;">지목: ${esc(it.jimok)}</span>` : ''}
                ${it.is_share ? `<span style="background:#fee2e2;color:#b91c1c;padding:1px 5px;border-radius:4px;font-size:10.8px;font-weight:800;">공유지분</span>` : ''}
              </div>
              <div style="display:inline-flex;gap:4px;flex-shrink:0;">
                <a class="saju-ext-link" href="/api/properties/${it.id}/disco-redirect" target="_blank" rel="noopener noreferrer" style="padding:2px 7px;border-radius:5px;border:1px solid #86efac;background:#f0fdf4;color:#15803d;font-size:10.8px;font-weight:700;text-decoration:none;">디스코 ↗</a>
                <button type="button" class="saju-ext-link" onclick="event.stopPropagation(); if (window.openLandUseModal) window.openLandUseModal(${it.id});" style="padding:2px 7px;border-radius:5px;border:1px solid #93c5fd;background:#eff6ff;color:#1d4ed8;font-size:10.8px;font-weight:700;cursor:pointer;font-family:inherit;">토지이음</button>
              </div>
            </div>
            <div style="font-size:12.8px;font-weight:700;color:#0f172a;margin-top:3px;">${esc(it.address || '-')}</div>
            <div style="font-size:11.3px;color:#475569;margin-top:2px;">
              <strong>${esc(it.detailed_type || it.property_type || '')}</strong>
              ${it.court_name ? ` · ${esc(it.court_name)}` : ''}
              · <span style="display:inline-block;padding:1px 6px;border-radius:4px;font-size:10.8px;font-weight:700;${capStyle}">${esc(it.bid_verdict || rfd.can_handle_special || '')}</span>
            </div>
            ${it.legal_points ? `<div style="font-size:11px;color:#475569;margin-top:4px;line-height:1.45;"><strong>⚖️</strong> ${esc(it.legal_points)}</div>` : ''}
          </div>
          <div style="text-align:right;white-space:nowrap;flex-shrink:0;">
            <div style="font-size:10.8px;color:#64748b;">감 ${esc(fmtWon(it.appraisal_price))}</div>
            <div style="font-size:14px;font-weight:800;color:#1d4ed8;margin:2px 0;">최 ${esc(fmtWon(it.min_price))}</div>
            <div style="font-size:10.8px;color:#475569;">${it.discount_pct && it.discount_pct < 100 ? `${it.discount_pct}% · ` : ''}유찰 ${Number(it.fail_count || 0)}회</div>
            <div style="font-size:10.8px;color:#2563eb;font-weight:700;margin-top:5px;">상세 보기 ↗</div>
          </div>
        </div>
      `;
    }).join('') : `
      <div style="padding:20px;text-align:center;color:#64748b;background:#f8fafc;border-radius:10px;font-size:12.5px;">
        ${dayObj.total_count > 0
          ? '선택한 필터에 해당하는 매물이 없습니다. 출처 탭 또는 지분제외를 해제해 보세요.'
          : '이 날짜에는 예정된 경매·공매 매각기일이 없습니다. 위 사주 4대 행동 판정과 소유권이전 일정 참고용으로 활용하세요.'}
      </div>
    `;

    return `
      <div id="sajuCalDayDetailPanel" style="margin-top:14px;border:2px solid ${st.bannerBorder};border-radius:12px;overflow:hidden;background:#ffffff;">
        <div style="background:${st.bannerBg};padding:13px 16px;border-bottom:1px solid ${st.bannerBorder};">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:6px;">
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
              <strong style="font-size:16px;color:#0f172a;">📅 ${esc(dayObj.date)} (${esc(dayObj.weekday_kr)})</strong>
              <span style="padding:3px 9px;border-radius:6px;background:#0f172a;color:#fff;font-size:12px;font-weight:800;">일진 ${esc(dayObj.ganzhi)}(${esc(dayObj.ganzhi_kr)})</span>
              ${dayObj.lunar_date ? `<span style="font-size:11.5px;color:#475569;font-weight:600;">${esc(dayObj.lunar_date)}</span>` : ''}
            </div>
            <span style="padding:4px 11px;border-radius:999px;background:${st.pillBg};color:${st.pillFg};font-size:12px;font-weight:800;">${esc(dayObj.day_grade_label)}</span>
          </div>
          <div style="font-size:13px;font-weight:800;color:${st.bannerFg};margin-bottom:5px;">💡 ${esc(dayObj.action_guide)}</div>
          <div style="font-size:12px;color:#334155;line-height:1.55;margin-bottom:7px;">${esc(dayObj.saju_detail || '')}</div>
          <div style="display:flex;gap:5px;flex-wrap:wrap;">${tagsHtml}</div>
          ${actionMatrixHtml}
        </div>

        ${renderPostBidTimelineHtml(dayObj)}

        <div style="padding:13px 16px;">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px;">
            <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
              ${srcTabs.map((t) => {
                const act = state.calDaySourceFilter === t.key;
                return `<button type="button" class="saju-cal-src-btn" data-src="${esc(t.key)}" style="padding:5px 10px;border-radius:7px;border:1.5px solid ${act ? '#1d4ed8' : '#cbd5e1'};background:${act ? '#eff6ff' : '#fff'};color:${act ? '#1d4ed8' : '#475569'};font-size:11.5px;font-weight:700;cursor:pointer;">${esc(t.label)}</button>`;
              }).join('')}
              <button type="button" id="btnSajuCalExcludeShare" style="padding:5px 10px;border-radius:7px;border:1.5px solid ${state.calExcludeShare ? '#2563eb' : '#cbd5e1'};background:${state.calExcludeShare ? '#2563eb' : '#fff'};color:${state.calExcludeShare ? '#fff' : '#475569'};font-size:11.5px;font-weight:700;cursor:pointer;">🚫 지분제외</button>
            </div>
            ${dayObj.total_count > 25 ? `<span style="font-size:11px;color:#64748b;">이날 총 ${Number(dayObj.total_count).toLocaleString('ko-KR')}건 중 순수 사주궁합 TOP 25 표시</span>` : ''}
          </div>
          <div style="display:flex;flex-direction:column;gap:8px;">${listHtml}</div>
        </div>
      </div>
    `;
  }

  function renderCalendarSection(wrap) {
    const key = getCalendarCacheKey(state.calYear, state.calMonth);
    const calData = state.calCache[key];

    if (state.calLoading) {
      wrap.innerHTML = `<div style="padding:36px 16px;text-align:center;color:#334155;font-weight:700;">📅 ${state.calYear}년 ${state.calMonth}월 천문 일진 간지 × 실제 경매·공매 매각기일 · 소유권이전 길일 계산 중...</div>`;
      return;
    }
    if (state.calError) {
      wrap.innerHTML = `
        <div style="background:#fef2f2;border:1.5px solid #fca5a5;border-radius:12px;padding:18px;color:#991b1b;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
          <strong>${esc(state.calError)}</strong>
          <button type="button" id="btnRetrySajuCal" class="btn btn-outline btn-sm">다시 불러오기</button>
        </div>
      `;
      wrap.querySelector('#btnRetrySajuCal')?.addEventListener('click', () => loadCalendarMonth(state.calYear, state.calMonth));
      return;
    }
    if (!calData) {
      loadCalendarMonth(state.calYear, state.calMonth);
      return;
    }

    const sum = calData.summary || {};
    const days = Array.isArray(calData.days) ? calData.days : [];
    const availMonths = Array.isArray(sum.available_months) ? sum.available_months : [];
    const firstWd = days.length ? Number(days[0].weekday || 0) : 0;
    const totalCells = Math.ceil((firstWd + days.length) / 7) * 7;

    function renderSummaryChips(dayArr, chipBg, chipBorder, chipFg) {
      if (!dayArr || !dayArr.length) return '<span style="font-size:11.5px;color:#94a3b8;">해당 없음</span>';
      return dayArr.map((d) => {
        const cntLabel = d.total_count > 0 ? ` · ${d.total_count}건` : '';
        return `<button type="button" class="saju-cal-jump-day" data-date="${esc(d.date)}" style="padding:3px 8px;border-radius:999px;border:1px solid ${chipBorder};background:${chipBg};color:${chipFg};font-size:11.2px;font-weight:700;cursor:pointer;white-space:nowrap;">${d.day}일(${esc(d.weekday_kr)}·${esc(d.ganzhi)})${cntLabel}</button>`;
      }).join('');
    }

    let cellsHtml = '';
    for (let i = 0; i < totalCells; i++) {
      const dayIdx = i - firstWd;
      if (dayIdx < 0 || dayIdx >= days.length) {
        cellsHtml += `<div style="min-height:94px;border-radius:9px;background:#f8fafc;border:1px dashed #e2e8f0;"></div>`;
        continue;
      }
      const d = days[dayIdx];
      const st = CAL_GRADE_STYLE[d.day_grade] || CAL_GRADE_STYLE.normal;
      const isSel = d.date === state.selectedCalDate;
      const wdColor = d.weekday === 0 ? '#dc2626' : (d.weekday === 6 ? '#2563eb' : '#0f172a');

      const badges = [];
      if (d.court_count > 0) {
        badges.push(`<span style="display:inline-block;padding:1px 5px;border-radius:4px;background:#1e3a8a;color:#fff;font-size:10px;font-weight:700;">경매 ${d.court_count}</span>`);
      }
      if (d.onbid_count > 0) {
        badges.push(`<span style="display:inline-block;padding:1px 5px;border-radius:4px;background:#0f766e;color:#fff;font-size:10px;font-weight:700;">공매 ${d.onbid_count}</span>`);
      }
      if (d.bankruptcy_count > 0) {
        badges.push(`<span style="display:inline-block;padding:1px 5px;border-radius:4px;background:#7c3aed;color:#fff;font-size:10px;font-weight:700;">파산 ${d.bankruptcy_count}</span>`);
      }

      cellsHtml += `
        <button type="button" class="saju-cal-cell" data-date="${esc(d.date)}" style="text-align:left;min-height:98px;padding:7px 7px 6px;border-radius:9px;background:${st.cellBg};border:${isSel ? '2.5px solid #1e3a8a' : `1.5px solid ${st.cellBorder}`};box-shadow:${isSel ? '0 0 0 2px rgba(30,58,138,0.18)' : 'none'};cursor:pointer;display:flex;flex-direction:column;justify-content:space-between;gap:4px;font-family:inherit;transition:transform 0.08s;">
          <div>
            <div style="display:flex;justify-content:space-between;align-items:baseline;gap:3px;">
              <span style="font-size:14px;font-weight:800;color:${wdColor};">${d.day}</span>
              <span style="font-size:11px;font-weight:800;color:#334155;">${esc(d.ganzhi)}<span style="font-size:9.5px;font-weight:600;color:#64748b;margin-left:2px;">${esc(d.ganzhi_kr)}</span></span>
            </div>
            <div style="margin-top:4px;display:flex;align-items:center;gap:3px;flex-wrap:wrap;">
              <span style="display:inline-block;padding:1.5px 6px;border-radius:999px;background:${st.pillBg};color:${st.pillFg};font-size:10px;font-weight:800;line-height:1.3;">${esc(st.pillText)}</span>
              ${d.is_cheoneul ? '<span style="font-size:10px;font-weight:800;color:#b45309;" title="천을귀인">★귀인</span>' : ''}
            </div>
          </div>
          <div style="display:flex;gap:3px;flex-wrap:wrap;align-items:center;margin-top:2px;">
            ${badges.length ? badges.join('') : '<span style="font-size:9.8px;color:#94a3b8;">기일 없음</span>'}
          </div>
        </button>
      `;
    }

    const selectedDayObj = days.find((d) => d.date === state.selectedCalDate) || days[0];

    const quickMonthBtns = availMonths.slice(0, 6).map((am) => {
      const act = am.year === state.calYear && am.month === state.calMonth;
      return `<button type="button" class="saju-cal-ym-pill" data-y="${am.year}" data-m="${am.month}" style="padding:4px 9px;border-radius:999px;border:1.5px solid ${act ? '#059669' : '#cbd5e1'};background:${act ? '#059669' : '#fff'};color:${act ? '#fff' : '#334155'};font-size:11.3px;font-weight:700;cursor:pointer;">${am.year}.${String(am.month).padStart(2, '0')} (${Number(am.total).toLocaleString('ko-KR')}건)</button>`;
    }).join('');

    wrap.innerHTML = `
      <!-- Month Header & Navigation + Quick Live Months -->
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:10px;">
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          <button type="button" id="btnSajuCalPrev" style="padding:6px 12px;border-radius:8px;border:1.5px solid #cbd5e1;background:#fff;color:#0f172a;font-size:12.5px;font-weight:800;cursor:pointer;">◀ 이전달</button>
          <strong style="font-size:17px;color:#0f172a;min-width:118px;text-align:center;">${state.calYear}년 ${state.calMonth}월</strong>
          <button type="button" id="btnSajuCalNext" style="padding:6px 12px;border-radius:8px;border:1.5px solid #cbd5e1;background:#fff;color:#0f172a;font-size:12.5px;font-weight:800;cursor:pointer;">다음달 ▶</button>
          ${quickMonthBtns ? `<div style="display:inline-flex;gap:4px;flex-wrap:wrap;margin-left:4px;">${quickMonthBtns}</div>` : ''}
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;font-size:11.8px;color:#334155;">
          <span>이달 예정 <strong>${Number(sum.total_auctions || 0).toLocaleString('ko-KR')}건</strong></span>
          <span style="color:#1e3a8a;font-weight:700;">경매 ${Number(sum.court_total || 0).toLocaleString('ko-KR')}</span>
          <span style="color:#0f766e;font-weight:700;">공매 ${Number(sum.onbid_total || 0).toLocaleString('ko-KR')}</span>
          <span style="color:#7c3aed;font-weight:700;">파산 ${Number(sum.bankruptcy_total || 0).toLocaleString('ko-KR')}</span>
        </div>
      </div>

      <!-- Top Monthly Summary Strip (Best Bid / Good Transfer / Avoid) -->
      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:10px;margin-bottom:14px;">
        <div style="background:#f0fdf4;border:1.5px solid #86efac;border-radius:10px;padding:10px 12px;">
          <div style="font-size:12.3px;font-weight:800;color:#166534;margin-bottom:6px;">🟢 낙찰 받으면 좋은 날 · 입찰대길 (${Number(sum.best_bid_count || 0)}일)</div>
          <div style="display:flex;gap:4px;flex-wrap:wrap;">${renderSummaryChips(sum.best_bid_days, '#ffffff', '#86efac', '#166534')}</div>
        </div>
        <div style="background:#eff6ff;border:1.5px solid #93c5fd;border-radius:10px;padding:10px 12px;">
          <div style="font-size:12.3px;font-weight:800;color:#1e40af;margin-bottom:6px;">🔵 잔금·계약·소유권이전 추천 길일 (${Number(sum.good_transfer_count || 0)}일)</div>
          <div style="display:flex;gap:4px;flex-wrap:wrap;">${renderSummaryChips(sum.good_transfer_days, '#ffffff', '#93c5fd', '#1e40af')}</div>
        </div>
        <div style="background:#fef2f2;border:1.5px solid #fca5a5;border-radius:10px;padding:10px 12px;">
          <div style="font-size:12.3px;font-weight:800;color:#991b1b;margin-bottom:6px;">🔴 낙찰·이전 피해야 할 흉일 (${Number(sum.avoid_count || 0)}일 · 일지충 ${esc(sum.chung_branch || '')}/기신 ${esc(sum.gisin_kr || '')})</div>
          <div style="display:flex;gap:4px;flex-wrap:wrap;">${renderSummaryChips(sum.avoid_days, '#ffffff', '#fca5a5', '#991b1b')}</div>
        </div>
      </div>

      <!-- 7-Column Korean Monthly Calendar Grid -->
      <div style="overflow-x:auto;">
        <div style="min-width:680px;">
          <div style="display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:6px;margin-bottom:6px;text-align:center;font-size:12px;font-weight:800;">
            <div style="padding:5px;color:#dc2626;background:#fef2f2;border-radius:6px;">일</div>
            <div style="padding:5px;color:#334155;background:#f1f5f9;border-radius:6px;">월</div>
            <div style="padding:5px;color:#334155;background:#f1f5f9;border-radius:6px;">화</div>
            <div style="padding:5px;color:#334155;background:#f1f5f9;border-radius:6px;">수</div>
            <div style="padding:5px;color:#334155;background:#f1f5f9;border-radius:6px;">목</div>
            <div style="padding:5px;color:#334155;background:#f1f5f9;border-radius:6px;">금</div>
            <div style="padding:5px;color:#2563eb;background:#eff6ff;border-radius:6px;">토</div>
          </div>
          <div style="display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:6px;">
            ${cellsHtml}
          </div>
        </div>
      </div>

      <!-- Selected Day Detail + Post-Bid Ownership Transfer Timeline + Live Scheduled Auctions -->
      ${renderCalendarDayDetail(selectedDayObj)}
    `;

    // Month Prev/Next & Quick Month navigation
    wrap.querySelector('#btnSajuCalPrev')?.addEventListener('click', () => {
      let y = state.calYear;
      let m = state.calMonth - 1;
      if (m < 1) { m = 12; y -= 1; }
      state.selectedCalDate = '';
      loadCalendarMonth(y, m);
    });
    wrap.querySelector('#btnSajuCalNext')?.addEventListener('click', () => {
      let y = state.calYear;
      let m = state.calMonth + 1;
      if (m > 12) { m = 1; y += 1; }
      state.selectedCalDate = '';
      loadCalendarMonth(y, m);
    });
    wrap.querySelectorAll('.saju-cal-ym-pill').forEach((b) => {
      b.addEventListener('click', () => {
        const y = Number(b.dataset.y);
        const m = Number(b.dataset.m);
        if (y && m) {
          state.selectedCalDate = '';
          loadCalendarMonth(y, m);
        }
      });
    });

    // Click any calendar date cell or summary chip
    function selectCalDate(dateStr, scrollToPanel) {
      state.selectedCalDate = dateStr;
      state.calDaySourceFilter = '전체';
      renderCalendarSection(wrap);
      if (scrollToPanel) {
        document.getElementById('sajuCalDayDetailPanel')?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      }
    }
    wrap.querySelectorAll('.saju-cal-cell').forEach((cell) => {
      cell.addEventListener('click', () => selectCalDate(cell.dataset.date || '', true));
    });
    wrap.querySelectorAll('.saju-cal-jump-day').forEach((chip) => {
      chip.addEventListener('click', () => selectCalDate(chip.dataset.date || '', true));
    });

    // Post-Bid Timeline mode (Court vs Onbid)
    wrap.querySelectorAll('.saju-tl-mode-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.calTimelineMode = btn.dataset.tlMode === 'onbid' ? 'onbid' : 'court';
        renderCalendarSection(wrap);
      });
    });

    // Source sub-filter & Share exclusion inside selected day detail
    wrap.querySelectorAll('.saju-cal-src-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.calDaySourceFilter = btn.dataset.src || '전체';
        renderCalendarSection(wrap);
      });
    });
    wrap.querySelector('#btnSajuCalExcludeShare')?.addEventListener('click', () => {
      state.calExcludeShare = !state.calExcludeShare;
      renderCalendarSection(wrap);
    });

    // Click scheduled property card -> open detail modal/drawer
    wrap.querySelectorAll('.saju-ext-link').forEach((a) => {
      a.addEventListener('click', (ev) => ev.stopPropagation());
    });
    wrap.querySelectorAll('.saju-cal-prop-card').forEach((card) => {
      card.addEventListener('click', () => {
        const pid = Number(card.dataset.propId);
        if (pid && typeof global.openPropertyDetailById === 'function') {
          global.openPropertyDetailById(pid);
        }
      });
    });
  }

  function renderResult(data) {
    const slot = document.getElementById('sajuResultSlot');
    if (!slot) return;
    const ch = data.chart || {};
    const pr = data.profile || {};
    const avoid = pr.avoid_profile || {};
    const cards = Array.isArray(data.classical_cards) ? data.classical_cards : [];
    const pillars = Array.isArray(ch.pillar_details) ? ch.pillar_details : [];
    const elemPct = pr.elem_pct || {};
    const yStyle = ELEM_COLORS[pr.yongsin_kr] || ELEM_COLORS['토(土)'];
    const hStyle = ELEM_COLORS[pr.heesin_kr] || ELEM_COLORS['목(木)'];
    const gStyle = ELEM_COLORS[pr.gisin_kr] || ELEM_COLORS['금(金)'];

    const pillarsHtml = pillars.slice().reverse().map((d) => {
      const isDay = d.slot === '일주';
      return `
        <div style="flex:1 1 82px;background:${isDay ? '#eef2ff' : '#f8fafc'};border:${isDay ? '2px solid #4f46e5' : '1px solid #cbd5e1'};border-radius:10px;padding:9px 8px;text-align:center;min-width:82px;position:relative;">
          <div style="font-size:11px;color:${isDay ? '#4338ca' : '#64748b'};font-weight:800;">${esc(d.slot)}${isDay ? ' · 본인' : ''}</div>
          <div style="font-size:22px;font-weight:800;color:#0f172a;margin:2px 0;">${esc(d.ganzhi)}</div>
          <div style="font-size:12px;color:#334155;font-weight:700;">${esc(d.ganzhi_kr)}</div>
          <div style="font-size:10.5px;color:#475569;margin-top:3px;">${esc(d.stem_ten_god)} / ${esc(d.branch_ten_god)}</div>
          <div style="font-size:10px;color:#64748b;">12운성: ${esc(d.twelve_stage)}</div>
        </div>
      `;
    }).join('');

    const dw = ch.daewoon_current || null;
    const dwHtml = dw
      ? `<span style="display:inline-flex;align-items:center;gap:4px;background:#fef3c7;border:1px solid #fcd34d;color:#92400e;padding:3px 9px;border-radius:6px;font-size:11.5px;font-weight:700;">현재 대운: ${esc(dw.ganzhi)}(${esc(dw.ganzhi_kr)}) · ${esc(dw.start_year)}~${esc(dw.end_year)} (${esc(dw.ten_god_stem)}/${esc(dw.ten_god_branch)})</span>`
      : '';
    const relList = Array.isArray(ch.relations) ? ch.relations.slice(0, 5) : [];
    const relHtml = relList.length
      ? relList.map((r) => `<span style="background:#f1f5f9;color:#475569;padding:2px 7px;border-radius:5px;font-size:11px;font-weight:600;">${esc(r)}</span>`).join('')
      : '';

    const elemBarsHtml = ['木', '火', '土', '金', '水'].map((e) => {
      const lbl = RAW_ELEM_KEY[e];
      const pct = Number(elemPct[e] || 0);
      const c = ELEM_COLORS[lbl];
      return `
        <div style="display:flex;align-items:center;gap:8px;font-size:12px;margin-bottom:5px;">
          <span style="width:48px;font-weight:700;color:${c.fg};">${esc(lbl)}</span>
          <div style="flex:1;height:10px;background:#f1f5f9;border-radius:999px;overflow:hidden;">
            <div style="width:${Math.min(100, pct)}%;height:100%;background:${c.bar};border-radius:999px;"></div>
          </div>
          <span style="width:44px;text-align:right;font-weight:700;color:#334155;">${pct.toFixed(1)}%</span>
        </div>
      `;
    }).join('');

    const timingHtml = (pr.timing_3y || []).map((t) => {
      const lvl = t.verdict_level || (String(t.verdict || '').includes('주의') ? 'warn' : (String(t.verdict || '').includes('대길') ? 'great' : 'good'));
      const boxStyle = lvl === 'warn'
        ? 'background:#fef2f2;border:1.5px solid #fca5a5;'
        : (lvl === 'great' ? 'background:#f0fdf4;border:1.5px solid #86efac;' : 'background:#f8fafc;border:1px solid #e2e8f0;');
      const txtColor = lvl === 'warn' ? '#b91c1c' : (lvl === 'great' ? '#15803d' : (lvl === 'neutral' ? '#475569' : '#1d4ed8'));
      return `
        <div style="${boxStyle}border-radius:8px;padding:8px 10px;font-size:12px;">
          <div style="font-weight:800;color:#0f172a;">${esc(t.year)}년 ${esc(t.ganzhi)}</div>
          <div style="color:#475569;font-size:11px;margin:2px 0;">${esc(t.elements)} · ${esc(t.ten_gods)}</div>
          <div style="font-weight:800;color:${txtColor};font-size:11.3px;line-height:1.35;">${esc(t.verdict)}</div>
        </div>
      `;
    }).join('');

    const yongRegions = Array.isArray(pr.yongsin_regions) && pr.yongsin_regions.length ? pr.yongsin_regions : (pr.recommended_regions || []).slice(0, 5);
    const heeRegions = Array.isArray(pr.heesin_regions) ? pr.heesin_regions : [];

    const cardsHtml = cards.map((c) => `
      <div style="background:#faf5ff;border:1px solid #e9d5ff;border-radius:8px;padding:9px 11px;font-size:12px;">
        <div style="font-weight:700;color:#6b21a8;margin-bottom:3px;">[${esc(c.card_id)}] ${esc(c.classic)} — ${esc(c.title)}</div>
        <div style="color:#334155;line-height:1.5;">${esc(c.rule)}</div>
      </div>
    `).join('');

    slot.innerHTML = `
      <!-- Top Quick-Jump Bar so Calendar, Good Lands & Danger Lands are 1-click instant -->
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;justify-content:space-between;background:#ffffff;border:1.5px solid #cbd5e1;border-radius:12px;padding:10px 14px;margin-bottom:14px;box-shadow:0 2px 8px rgba(15,23,42,0.04);">
        <div style="display:flex;gap:7px;flex-wrap:wrap;align-items:center;">
          <button type="button" id="btnTopJumpCalendar" style="padding:7px 14px;border-radius:9px;border:1.5px solid #059669;background:#059669;color:#fff;font-size:12.5px;font-weight:800;cursor:pointer;">📅 낙찰 길일·흉일 &amp; 소유권이전 달력</button>
          <button type="button" id="btnTopJumpGood" style="padding:7px 14px;border-radius:9px;border:1.5px solid #2563eb;background:#eff6ff;color:#1d4ed8;font-size:12.5px;font-weight:800;cursor:pointer;">✅ 사주 맞춤 매물 (${Number(data.matched_count || 0).toLocaleString('ko-KR')}건)</button>
          <button type="button" id="btnTopJumpDanger" style="padding:7px 14px;border-radius:9px;border:1.5px solid #fca5a5;background:#fef2f2;color:#b91c1c;font-size:12.5px;font-weight:800;cursor:pointer;">🚨 사면 큰일 나는 매물 (${Number(data.danger_count || 0).toLocaleString('ko-KR')}건)</button>
        </div>
        <span style="font-size:11.5px;color:#475569;font-weight:700;">💡 달력에서 날짜 클릭 → 그날 경공매 기일 + 낙찰 시 잔금·소유권이전 최적 길일 자동 계산</span>
      </div>

      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:14px;margin-bottom:14px;">
        <div style="background:#fff;border:1px solid #e2e8f0;border-radius:14px;padding:16px 18px;">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;gap:8px;flex-wrap:wrap;">
            <strong style="font-size:15px;color:#0f172a;">📜 확정 만세력 원국</strong>
            <span style="font-size:11.5px;background:#f1f5f9;color:#334155;padding:3px 9px;border-radius:999px;font-weight:700;">${esc(ch.gender)} · ${esc(pr.strength)}${ch.is_samju ? ' · 삼주(시간모름)' : ''}</span>
          </div>
          <div style="font-size:12px;color:#475569;margin-bottom:10px;line-height:1.5;">
            양력 <strong>${esc(ch.input_solar)}</strong> / ${esc(ch.input_lunar)}<br/>
            <span style="font-size:11px;color:#64748b;">보정: ${esc((ch.correction_notes || []).join(' · '))}</span>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px;">${pillarsHtml}</div>
          ${(dwHtml || relHtml) ? `<div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-bottom:12px;">${dwHtml}${relHtml}</div>` : ''}
          <div style="font-size:12px;font-weight:700;color:#334155;margin-bottom:6px;">오행 가중 분포 (월령 득령·지장간 반영)</div>
          ${elemBarsHtml}
        </div>

        <div style="background:#fff;border:1px solid #e2e8f0;border-radius:14px;padding:16px 18px;">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;gap:8px;flex-wrap:wrap;">
            <strong style="font-size:15px;color:#0f172a;">✅ 내 사주에 딱 맞는 지역 · 지목</strong>
            <button type="button" id="btnSajuAiSummary" class="btn btn-primary btn-sm">🤖 Gemini 3 총평 (추천+경고)</button>
          </div>
          <div style="display:flex;gap:7px;flex-wrap:wrap;margin-bottom:10px;">
            <span style="background:${yStyle.bg};color:${yStyle.fg};padding:5px 10px;border-radius:8px;font-size:12.3px;font-weight:800;">1순위 용신: ${esc(pr.yongsin_kr)} · ${esc(pr.yongsin_profile?.direction_kr || '')}</span>
            <span style="background:${hStyle.bg};color:${hStyle.fg};padding:5px 10px;border-radius:8px;font-size:12.3px;font-weight:700;">2순위 희신: ${esc(pr.heesin_kr)}</span>
            <span style="background:${gStyle.bg};color:${gStyle.fg};padding:5px 10px;border-radius:8px;font-size:12px;font-weight:700;">기신(주의): ${esc(pr.gisin_kr)}</span>
          </div>
          <div style="background:#f0f9ff;border:1px solid #bae6fd;border-radius:9px;padding:9px 11px;margin-bottom:10px;font-size:12px;color:#0c4a6e;">
            <div style="display:flex;flex-wrap:wrap;gap:5px;align-items:center;margin-bottom:${heeRegions.length ? '6px' : '0'};">
              <strong style="white-space:nowrap;">📍 1순위(용신) 추천 지역:</strong>
              ${yongRegions.map((r) => `<span style="background:#ffffff;border:1px solid #7dd3fc;color:#0369a1;padding:2px 8px;border-radius:999px;font-size:11.5px;font-weight:700;white-space:nowrap;">${esc(r)}</span>`).join('')}
            </div>
            ${heeRegions.length ? `
              <div style="display:flex;flex-wrap:wrap;gap:5px;align-items:center;">
                <strong style="white-space:nowrap;color:#475569;">보조(희신) 지역:</strong>
                ${heeRegions.map((r) => `<span style="background:#f8fafc;border:1px solid #cbd5e1;color:#475569;padding:2px 8px;border-radius:999px;font-size:11.2px;font-weight:600;white-space:nowrap;">${esc(r)}</span>`).join('')}
              </div>
            ` : ''}
          </div>
          <div style="font-size:12.2px;color:#1e293b;line-height:1.6;margin-bottom:8px;">
            <strong>• 용신 판독:</strong> ${esc(pr.yongsin_basis)}<br/>
            <strong>• 유리한 지목·유형:</strong> ${esc((pr.yongsin_profile?.preferred_jimok || []).join(', '))} — ${esc(pr.yongsin_profile?.headline || '')}
          </div>
          <div style="font-size:12px;font-weight:700;color:#334155;margin:8px 0 6px 0;">2026~2028 세운 매수 타이밍</div>
          <div style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:6px;">${timingHtml}</div>
        </div>
      </div>

      <!-- 🎯 Auction Fortune & Share / Special-Property Aptitude Card -->
      ${pr.auction_aptitude ? `
        <div style="background:linear-gradient(90deg,#eff6ff,#f8fafc);border:1.5px solid #93c5fd;border-radius:14px;padding:14px 18px;margin-bottom:14px;">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:7px;">
            <strong style="font-size:14.5px;color:#1e3a8a;">🎯 내 사주 낙찰운세 · 지분/특수물건 감당력 판정</strong>
            <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
              <span style="padding:4px 10px;border-radius:999px;font-size:11.5px;font-weight:800;${pr.auction_aptitude.special_code === 'avoid_special' ? 'background:#fee2e2;color:#b91c1c;' : 'background:#dbeafe;color:#1d4ed8;'}">${esc(pr.auction_aptitude.special_label || '')}</span>
              <button type="button" id="btnJumpToCalendarTab" style="padding:4px 11px;border-radius:999px;border:1px solid #059669;background:#059669;color:#fff;font-size:11.5px;font-weight:700;cursor:pointer;">📅 길일·흉일 경매 달력 바로 보기 ↓</button>
            </div>
          </div>
          <div style="font-size:12.4px;color:#1e293b;line-height:1.68;">
            <strong>• 지분물건(공유지분) 판정:</strong> <span style="color:#b45309;font-weight:700;">${esc(pr.auction_aptitude.share_verdict || '')}</span><br/>
            <strong>• 특수물건 감당력:</strong> ${esc(pr.auction_aptitude.special_detail || '')}<br/>
            <strong>• 2026~2027 낙찰·입찰 운세:</strong> ${esc(pr.auction_aptitude.bid_fortune || '')}
          </div>
        </div>
      ` : ''}

      <!-- 📅 ALWAYS-VISIBLE STANDALONE SAJU AUCTION & OWNERSHIP-TRANSFER CALENDAR -->
      <section id="sajuStandaloneCalendarCard" style="background:#ffffff;border:2px solid #059669;border-radius:14px;padding:16px 18px;margin-bottom:16px;box-shadow:0 4px 14px rgba(5,150,105,0.08);">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:12px;padding-bottom:10px;border-bottom:1.5px solid #d1fae5;">
          <div>
            <h3 style="margin:0;font-size:16px;font-weight:800;color:#065f46;">📅 내 사주 경공매 길일·흉일 &amp; 소유권이전 달력</h3>
            <div style="font-size:11.8px;color:#475569;margin-top:2px;">
              <strong>🟢 낙찰 받으면 좋은 날(입찰대길)</strong> · <strong>🔵 잔금·소유권이전 길일</strong> · <strong>🔴 피해야 할 흉일</strong>을 실제 경매·공매 기일과 함께 표시합니다. 날짜를 누르면 <strong>매각허가→확정→소유권이전 최적 평일 TOP 4</strong>가 자동 계산됩니다.
            </div>
          </div>
          <span style="padding:4px 10px;border-radius:999px;background:#ecfdf5;border:1px solid #6ee7b7;color:#047857;font-size:11.2px;font-weight:800;">정밀 만세력 일진 × 실경공매 기일</span>
        </div>
        <div id="sajuStandaloneCalendarWrap"></div>
      </section>

      <!-- 🚨 Dedicated "사면 큰일 나는 땅" Red Warning Box -->
      <div style="background:#fef2f2;border:1.5px solid #fca5a5;border-radius:14px;padding:14px 18px;margin-bottom:14px;">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:8px;">
          <strong style="font-size:14.5px;color:#991b1b;">🚨 내 사주에서 사면 큰일 나는 땅 · 지역 · 금기 (${esc(avoid.gisin_kr || pr.gisin_kr)} 기신 &amp; 일지 ${esc(avoid.day_branch || '')}↔${esc(avoid.chung_branch || '')}충)</strong>
          <button type="button" id="btnJumpToDangerTab" style="padding:5px 12px;border-radius:999px;border:1px solid #dc2626;background:#dc2626;color:#fff;font-size:11.5px;font-weight:700;cursor:pointer;">🚨 사면 큰일 나는 실매물 ${Number(data.danger_count || 0).toLocaleString('ko-KR')}건 바로 보기 ↓</button>
        </div>
        <div style="font-size:12.5px;color:#7f1d1d;line-height:1.65;">
          <strong>• 피해야 할 기신 지역:</strong> ${esc((avoid.avoid_regions || []).join(' · '))} (기신 ${esc(avoid.gisin_kr || '')} 과밀 지역)<br/>
          <strong>• 피해야 할 지목·패턴:</strong> ${esc(avoid.gisin_warning || '')}<br/>
          <strong>• 일지 충돌 방위 경고:</strong> ${esc(avoid.day_branch_warning || '')}
        </div>
      </div>

      <div id="sajuAiReportSlot"></div>

      ${cards.length ? `
        <details style="background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:12px 16px;margin-bottom:14px;">
          <summary style="cursor:pointer;font-size:13px;font-weight:700;color:#6b21a8;">📚 고전 명리 정제 DB(saju_kb_v3.sqlite) 실인용 원전 근거 ${cards.length}건 펼쳐보기</summary>
          <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:8px;margin-top:10px;">${cardsHtml}</div>
        </details>
      ` : ''}

      <div id="sajuMainTableCard" style="background:#fff;border:1px solid #e2e8f0;border-radius:14px;padding:16px 18px;">
        <!-- Bold 3-Mode Switch: Good Lands / Danger Lands / Saju Auction Calendar -->
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;justify-content:space-between;margin-bottom:12px;padding-bottom:10px;border-bottom:2px solid #e2e8f0;">
          <div style="display:flex;gap:8px;flex-wrap:wrap;">
            <button type="button" id="btnSajuModeGood" style="padding:9px 16px;border-radius:10px;border:2px solid #1d4ed8;background:#1d4ed8;color:#fff;font-size:13.3px;font-weight:800;cursor:pointer;">
              ✅ 사주 맞춤 매물 (${Number(data.matched_count || 0).toLocaleString('ko-KR')}건)
            </button>
            <button type="button" id="btnSajuModeDanger" style="padding:9px 16px;border-radius:10px;border:2px solid #fca5a5;background:#fef2f2;color:#b91c1c;font-size:13.3px;font-weight:800;cursor:pointer;">
              🚨 사면 큰일 나는 매물 (${Number(data.danger_count || 0).toLocaleString('ko-KR')}건)
            </button>
            <button type="button" id="btnSajuModeCalendar" style="padding:9px 16px;border-radius:10px;border:2px solid #6ee7b7;background:#ecfdf5;color:#047857;font-size:13.3px;font-weight:800;cursor:pointer;">
              📅 사주 경공매 길일·흉일 달력
            </button>
          </div>
          <span style="font-size:11.5px;color:#64748b;">
            전체 후보 ${Number(data.total_screened || 0).toLocaleString('ko-KR')}건 2축 정밀 평가 · 행 클릭 시 상세 권리·VWorld 도로 실조회
          </span>
        </div>

        <div id="sajuCatTabsBar" style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px;"></div>
        <div id="sajuRegionChipsBar" style="display:flex;gap:5px;flex-wrap:wrap;margin-bottom:12px;padding-bottom:10px;border-bottom:1px solid #e2e8f0;"></div>
        <div id="sajuTableDynamicWrap"></div>
      </div>
    `;

    function setMode(mode) {
      state.viewMode = mode;
      state.catFilter = '전체';
      state.regionChip = '전체';
      state.sortBy = 'fit_desc';
      state.page = 1;

      const bGood = document.getElementById('btnSajuModeGood');
      const bDan = document.getElementById('btnSajuModeDanger');
      const bCal = document.getElementById('btnSajuModeCalendar');

      if (bGood) {
        const act = mode === 'good';
        bGood.style.background = act ? '#1d4ed8' : '#eff6ff';
        bGood.style.color = act ? '#fff' : '#1d4ed8';
        bGood.style.borderColor = act ? '#1d4ed8' : '#93c5fd';
      }
      if (bDan) {
        const act = mode === 'danger';
        bDan.style.background = act ? '#dc2626' : '#fef2f2';
        bDan.style.color = act ? '#fff' : '#b91c1c';
        bDan.style.borderColor = act ? '#dc2626' : '#fca5a5';
      }
      if (bCal) {
        const act = mode === 'calendar';
        bCal.style.background = act ? '#059669' : '#ecfdf5';
        bCal.style.color = act ? '#fff' : '#047857';
        bCal.style.borderColor = act ? '#059669' : '#6ee7b7';
      }

      renderFilterBars();
      renderTableSection();
    }

    document.getElementById('btnSajuModeGood')?.addEventListener('click', () => setMode('good'));
    document.getElementById('btnSajuModeDanger')?.addEventListener('click', () => setMode('danger'));
    document.getElementById('btnSajuModeCalendar')?.addEventListener('click', () => {
      document.getElementById('sajuStandaloneCalendarCard')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
    document.getElementById('btnTopJumpCalendar')?.addEventListener('click', () => {
      document.getElementById('sajuStandaloneCalendarCard')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
    document.getElementById('btnTopJumpGood')?.addEventListener('click', () => {
      setMode('good');
      document.getElementById('sajuMainTableCard')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
    document.getElementById('btnTopJumpDanger')?.addEventListener('click', () => {
      setMode('danger');
      document.getElementById('sajuMainTableCard')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
    document.getElementById('btnJumpToDangerTab')?.addEventListener('click', () => {
      setMode('danger');
      document.getElementById('sajuMainTableCard')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
    document.getElementById('btnJumpToCalendarTab')?.addEventListener('click', () => {
      document.getElementById('sajuStandaloneCalendarCard')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });

    setMode(state.viewMode);
    // IMMEDIATELY auto-load the standalone Saju Auction & Ownership-Transfer Calendar!
    loadCalendarMonth(state.calYear, state.calMonth);

    const btnAi = document.getElementById('btnSajuAiSummary');
    if (btnAi) {
      btnAi.addEventListener('click', async () => {
        const aiSlot = document.getElementById('sajuAiReportSlot');
        btnAi.disabled = true;
        btnAi.textContent = '🤖 Gemini 3 총평 생성 중...';
        try {
          const compactPayload = {
            ...data,
            items: (data.items || []).slice(0, 8),
            danger_items: (data.danger_items || []).slice(0, 8),
          };
          const resp = await fetch('/api/saju/ai-summary', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ match_result: compactPayload }),
          });
          const res = await resp.json();
          if (aiSlot && res.report) {
            aiSlot.innerHTML = `
              <div style="background:#f0f9ff;border:1.5px solid #38bdf8;border-radius:14px;padding:16px 18px;margin-bottom:14px;">
                <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;gap:8px;">
                  <strong style="color:#0369a1;font-size:14.5px;">🤖 사주×부동산 맞춤 총평 (✅ 추천 + 🚨 사면 큰일 나는 땅 경고)</strong>
                  <span style="background:${res.live_ai ? '#059669' : '#64748b'};color:#fff;font-size:11px;font-weight:700;padding:3px 9px;border-radius:999px;">${esc(res.provider || 'AI')}</span>
                </div>
                <pre style="white-space:pre-wrap;font-family:inherit;font-size:13px;line-height:1.7;color:#0f172a;margin:0;">${esc(res.report)}</pre>
              </div>
            `;
            aiSlot.scrollIntoView({ behavior: 'smooth', block: 'center' });
          }
        } catch (err) {
          if (aiSlot) {
            aiSlot.innerHTML = `<div style="background:#fef2f2;border:1px solid #fca5a5;border-radius:10px;padding:12px;color:#991b1b;margin-bottom:14px;">AI 총평 생성 오류: ${esc(err.message)}</div>`;
          }
        } finally {
          btnAi.disabled = false;
          btnAi.textContent = '🤖 Gemini 3 총평 (추천+경고)';
        }
      });
    }
  }

  function initSajuLandTab() {
    const view = document.getElementById('sajuView');
    if (!view) return;
    if (!state.initialized) {
      renderShell(view);
      state.initialized = true;
    }
  }

  function removeClosedItem(propId) {
    if (!state.lastMatch) return;
    const pid = Number(propId);
    const prevGood = (state.lastMatch.items || []).length;
    const prevDanger = (state.lastMatch.danger_items || []).length;
    state.lastMatch.items = (state.lastMatch.items || []).filter((x) => Number(x.id) !== pid);
    state.lastMatch.danger_items = (state.lastMatch.danger_items || []).filter((x) => Number(x.id) !== pid);
    if (state.lastMatch.items.length !== prevGood || state.lastMatch.danger_items.length !== prevDanger) {
      state.lastMatch.matched_count = state.lastMatch.items.length;
      state.lastMatch.danger_count = state.lastMatch.danger_items.length;
      state.calCache = {};
      renderResult(state.lastMatch);
    }
  }

  global.SajuLandUI = {
    init: initSajuLandTab,
    runMatch: runMatch,
    removeClosedItem: removeClosedItem,
    jumpToCalendarDate: jumpToCalendarDate,
  };
})(window);
