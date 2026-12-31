/* ==========================================================================
   Left-Sidebar Accordion Precision Filter (precision_filter.js)
   - Sticky 310px left sidebar with 7 collapsible sections + active counts/dots:
     1. 지역·법원 (지역별 3단 시·도→시·군·구→읍·면·동 / 법원별)
     2. 용도 (주거용건물·상업용건물·토지·기타 탭 + 2열 세부종목 다중선택)
     3. 유찰횟수 · 물건상태
     4. 특수권리 (정확히 19종 — [제외하기 | 선택보기] + 항목별 [보기/제외])
     5. 감정가 / 최저가 (듀얼 슬라이더 + min/max 입력)
     6. 토지 / 건물면적 (평) (듀얼 슬라이더 + min/max 입력)
     7. 지분 · 도로접면 · 출처 · 등급
   - Sticky bottom footer: [초기화] + solid black full-width [검색하기]
   - Active removable blue/red chips mounted in #pfActiveChipsMount above table
   ========================================================================== */
(function (global) {
  'use strict';

  const USAGE_TREE = [
    {
      group: '주거용건물',
      short: '주거용',
      subtypes: [
        '주거용 전체', '아파트', '주상복합', '다세대', '연립',
        '도시생활주택', '단독주택', '다가구', '근린주택', '오피스텔',
      ],
    },
    {
      group: '상업용건물',
      short: '상업용',
      subtypes: [
        '상업용 전체', '근린상가', '근린시설', '점포', '오피스텔',
        '공장', '창고', '지식산업센터', '주유소', '숙박',
      ],
    },
    {
      group: '토지',
      short: '토지',
      subtypes: [
        '토지 전체', '대지', '임야', '농지(전·답)', '전',
        '답', '과수원', '잡종지',
      ],
    },
    {
      group: '기타',
      short: '기타',
      subtypes: ['기타 전체', '파산재산'],
    },
  ];

  const FAIL_OPTIONS = [
    { value: '', label: '전체' },
    { value: '0', label: '신건' },
    { value: '1', label: '1회' },
    { value: '2', label: '2회' },
    { value: '3', label: '3회' },
    { value: '4', label: '4회' },
    { value: '5+', label: '5회~' },
  ];

  const STATUS_OPTIONS = [
    { value: '진행중', label: '진행중' },
    { value: '신건', label: '신건' },
    { value: '낙찰', label: '낙찰' },
    { value: '취하/취소', label: '취하·취소' },
    { value: '전체', label: '전체' },
  ];

  // Exact 19 special rights in 4 groups (2 + 5 + 6 + 6 = 19)
  const SPECIAL_RIGHT_GROUPS = [
    {
      group: '임차인',
      items: [
        { key: '선순위임차인', label: '선순위임차인' },
        { key: '임차권등기', label: '임차권등기' },
      ],
    },
    {
      group: '등기에서 확인',
      items: [
        { key: '선순위전세권', label: '선순위전세권' },
        { key: '선순위가등기', label: '선순위가등기' },
        { key: '선순위가처분', label: '선순위가처분' },
        { key: '대지권미등기', label: '대지권미등기' },
        { key: '토지별도등기', label: '토지별도등기' },
      ],
    },
    {
      group: '등기 외',
      items: [
        { key: '위반건축물', label: '위반건축물' },
        { key: '법정지상권', label: '법정지상권' },
        { key: '유치권', label: '유치권' },
        { key: '건물만매각', label: '건물만매각' },
        { key: '토지만매각', label: '토지만매각' },
        { key: '분묘기지권', label: '분묘기지권' },
      ],
    },
    {
      group: '기타',
      items: [
        { key: '재매각', label: '재매각' },
        { key: '형식적경매', label: '형식적경매' },
        { key: '특별매각조건', label: '특별매각조건' },
        { key: '농지취득자격증명', label: '농지취득자격증명' },
        { key: '맹지', label: '맹지' },
        { key: '대항력포기', label: '대항력포기' },
      ],
    },
  ];

  const ALL_RIGHT_KEYS = SPECIAL_RIGHT_GROUPS.flatMap((g) => g.items.map((i) => i.key));

  // Sub-section 1: 국토계획법 제36조 법정 21종 용도지역 (도시지역 16종 / 비도시지역 5종 완전 개별 분리)
  const LAND_USE_HIERARCHY = [
    {
      tierId: 'urban',
      tierLabel: '🏙 도시지역 (16종)',
      groups: [
        {
          groupId: 'res',
          groupLabel: '주거지역 (전1·2 / 일1·2·3 / 준)',
          cols: 3,
          items: [
            { key: '제1종전용주거지역', label: '1종전용', full: '제1종전용주거지역' },
            { key: '제2종전용주거지역', label: '2종전용', full: '제2종전용주거지역' },
            { key: '제1종일반주거지역', label: '1종일반', full: '제1종일반주거지역' },
            { key: '제2종일반주거지역', label: '2종일반', full: '제2종일반주거지역' },
            { key: '제3종일반주거지역', label: '3종일반', full: '제3종일반주거지역' },
            { key: '준주거지역', label: '준주거', full: '준주거지역' },
          ],
        },
        {
          groupId: 'com',
          groupLabel: '상업지역 (중·일·유·근)',
          cols: 2,
          items: [
            { key: '중심상업지역', label: '중심상업', full: '중심상업지역' },
            { key: '일반상업지역', label: '일반상업', full: '일반상업지역' },
            { key: '유통상업지역', label: '유통상업', full: '유통상업지역' },
            { key: '근린상업지역', label: '근린상업', full: '근린상업지역' },
          ],
        },
        {
          groupId: 'ind',
          groupLabel: '공업지역 (전·일·준)',
          cols: 3,
          items: [
            { key: '전용공업지역', label: '전용공업', full: '전용공업지역' },
            { key: '일반공업지역', label: '일반공업', full: '일반공업지역' },
            { key: '준공업지역', label: '준공업', full: '준공업지역' },
          ],
        },
        {
          groupId: 'grn',
          groupLabel: '녹지지역 (보·생·자)',
          cols: 3,
          items: [
            { key: '보전녹지지역', label: '보전녹지', full: '보전녹지지역' },
            { key: '생산녹지지역', label: '생산녹지', full: '생산녹지지역' },
            { key: '자연녹지지역', label: '자연녹지', full: '자연녹지지역' },
          ],
        },
      ],
    },
    {
      tierId: 'nonurban',
      tierLabel: '🌿 비도시지역 (5종)',
      groups: [
        {
          groupId: 'mng',
          groupLabel: '관리지역 (계·생·보)',
          cols: 3,
          items: [
            { key: '계획관리지역', label: '계획관리', full: '계획관리지역' },
            { key: '생산관리지역', label: '생산관리', full: '생산관리지역' },
            { key: '보전관리지역', label: '보전관리', full: '보전관리지역' },
          ],
        },
        {
          groupId: 'agrnat',
          groupLabel: '농림 · 자연환경보전',
          cols: 2,
          items: [
            { key: '농림지역', label: '농림지역', full: '농림지역' },
            { key: '자연환경보전지역', label: '자연환경보전', full: '자연환경보전지역' },
          ],
        },
      ],
    },
  ];

  const LAND_USE_ZONES = LAND_USE_HIERARCHY.flatMap((t) =>
    t.groups.flatMap((g) => g.items.map((it) => ({ key: it.key, label: it.full })))
  );

  // Sub-section 2: 용도지구 · 타법령 규제구역 (제외하기 / 포함보기 toggle)
  const REGULATORY_ZONES = [
    { key: '가축사육제한구역', label: '가축사육제한구역', sub: '가축분뇨법' },
    { key: '개발제한구역', label: '개발제한구역', sub: '그린벨트' },
    { key: '보전산지', label: '보전산지', sub: '산지관리법' },
    { key: '준보전산지', label: '준보전산지', sub: '산지전용 가능' },
    { key: '농업진흥구역', label: '농업진흥구역', sub: '절대농지' },
    { key: '자연취락지구', label: '자연취락지구', sub: '용도지구' },
    { key: '상수원보호구역', label: '상수원보호구역', sub: '수도법' },
    { key: '수변구역', label: '수변구역', sub: '수계법' },
    { key: '수질보전특별대책지역', label: '수질보전특별대책지역', sub: '팔당·대청' },
    { key: '배출시설설치제한지역', label: '배출시설설치제한지역', sub: '' },
    { key: '군사시설보호구역', label: '군사시설보호구역', sub: '군사법' },
    { key: '비행안전', label: '비행안전구역', sub: '고도제한' },
    { key: '자연보전권역', label: '자연보전권역', sub: '수도권정비' },
    { key: '과밀억제권역', label: '과밀억제권역', sub: '수도권정비' },
    { key: '지구단위계획구역', label: '지구단위계획구역', sub: '불허업종 확인' },
    { key: '문화재보호구역', label: '문화재보호구역', sub: '' },
    { key: '하천구역', label: '하천구역', sub: '' },
  ];

  const LAND_USE_LABEL_MAP = new Map(LAND_USE_ZONES.map((z) => [z.key, z.label]));
  const REG_ZONE_LABEL_MAP = new Map(REGULATORY_ZONES.map((z) => [z.key, z.key === '비행안전' ? '비행안전구역' : z.label]));

  const QUICK_TOPO_HEIGHT_OPTIONS = [
    { value: '', label: '전체 지형' },
    { value: 'exclude_steep', label: '🚫 급경사·고지 제외' },
    { value: '평지', label: '평지' },
    { value: '평지·완경사', label: '평지 · 완경사' },
    { value: '완경사', label: '완경사' },
    { value: '급경사', label: '급경사' },
    { value: '고지', label: '고지' },
  ];

  const QUICK_SLOPE_DEG_OPTIONS = [
    { value: '', label: '경사도 제한 없음' },
    { value: '10', label: 'DEM 10° 이하 (매우 완만)' },
    { value: '15', label: 'DEM 15° 이하 (수도권 조례)' },
    { value: '20', label: 'DEM 20° 이하 (시·군 조례)' },
    { value: '25', label: 'DEM 25° 이하 (산지법 상한)' },
  ];

  const QUICK_TOPO_SHAPE_OPTIONS = [
    { value: '', label: '전체 형상' },
    { value: 'good_shape', label: '정방 · 장방 · 사다리형' },
    { value: 'exclude_flag', label: '🚫 자루형·삼각형 제외' },
    { value: '정방형', label: '정방형' },
    { value: '사다리형', label: '사다리형' },
    { value: '부정형', label: '부정형' },
    { value: '자루형', label: '자루형' },
  ];

  const QUICK_SHARE_OPTIONS = [
    { value: 'all', label: '전체 (단독+지분)' },
    { value: 'exclude_share', label: '지분 제외 (단독만)' },
    { value: 'share_only', label: '지분 물건만' },
  ];

  const QUICK_ROAD_OPTIONS = [
    { value: '', label: '전체' },
    { value: '접도(차량가능)', label: '차량접도 확인' },
    { value: 'exclude_blind', label: '맹지 제외' },
    { value: '세로(차량불가)', label: '⚠ 세로(차량불가)' },
    { value: '맹지', label: '맹지' },
  ];

  const QUICK_SOURCE_OPTIONS = [
    { value: '', label: '전체 출처' },
    { value: '대법원경매', label: '대법원 경매' },
    { value: '온비드공매', label: '온비드 공매' },
    { value: '파산재산', label: '파산재산' },
  ];

  const QUICK_GRADE_OPTIONS = [
    { value: '', label: '전체 등급' },
    { value: 'A,B', label: 'A·B 공략 추천' },
    { value: 'A', label: 'A등급' },
    { value: 'B', label: 'B등급' },
    { value: 'C', label: 'C등급' },
    { value: '미분석', label: '미분석' },
  ];

  const APPR_MAX = 200000; // 20억 (만원) = 무제한
  const MINP_MAX = 100000; // 10억 (만원) = 무제한
  const AREA_MAX = 300;    // 300평 = 무제한

  const pf = {
    meta: { regions: [], courts: [] },
    metaLoaded: false,
    mobileOpen: false,

    // Multi-open accordion sections in left sidebar
    openSections: new Set(['region', 'usage', 'failStatus']),

    regionTabMode: 'region', // 'region' | 'court'
    courtSearch: '',
    activeUsageGroup: '주거용건물',

    // Selected filter values
    region: '',
    sigungu: '',
    emd: '',
    courtName: '',
    usageSubtypes: [],
    failFilter: '',
    statusMode: '진행중',

    rightsMode: 'exclude', // 'exclude' | 'include'
    excludedRights: new Set(),
    includedRights: new Set(),

    // Zoning & Regulatory Districts
    selectedLandUseZones: new Set(),
    regZoneMode: 'exclude', // 'exclude' | 'include'
    excludedRegZones: new Set(),
    includedRegZones: new Set(),

    // Price in 만원
    minAppraisalMan: 0,
    maxAppraisalMan: APPR_MAX,
    minPriceMan: 0,
    maxPriceMan: MINP_MAX,

    // Area in 평
    minLandPy: 0,
    maxLandPy: AREA_MAX,
    minBldgPy: 0,
    maxBldgPy: AREA_MAX,

    // Section 7 quick filters (synced with app.js selects)
    shareFilter: 'all',
    roadStatus: '',
    topoHeight: '',
    maxSlopeDeg: '',
    topoShape: '',
    source: '',
    grades: '',
  };

  function esc(v) {
    return String(v ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function fmtMan(man) {
    const m = Number(man || 0);
    if (m <= 0) return '최소';
    if (m >= 10000) {
      const eok = Math.floor(m / 10000);
      const rem = m % 10000;
      return rem > 0 ? `${eok}억 ${rem.toLocaleString('ko-KR')}만` : `${eok}억`;
    }
    return `${m.toLocaleString('ko-KR')}만`;
  }

  function getSelectedRegionObj() {
    if (!pf.region) return null;
    return (pf.meta.regions || []).find((r) => r.name === pf.region) || null;
  }

  function getSelectedSggObj() {
    const rObj = getSelectedRegionObj();
    if (!rObj || !pf.sigungu) return null;
    return (rObj.sigungus || []).find((s) => s.name === pf.sigungu) || null;
  }

  function buildActiveChips() {
    const chips = [];
    if (pf.courtName) {
      chips.push({ key: 'court', label: `법원: ${pf.courtName}`, cls: 'chip-inc' });
    } else if (pf.region) {
      const locLbl = [pf.region, pf.sigungu || '전체', pf.emd].filter(Boolean).join(' ');
      chips.push({ key: 'region', label: locLbl, cls: 'chip-inc' });
    }
    pf.usageSubtypes.forEach((st) => {
      chips.push({ key: `usage:${st}`, label: st, cls: 'chip-inc' });
    });
    if (pf.failFilter) {
      const fObj = FAIL_OPTIONS.find((x) => x.value === pf.failFilter);
      const lbl = pf.failFilter === '0' ? '유찰0회(신건)' : `유찰 ${fObj ? fObj.label : pf.failFilter}`;
      chips.push({ key: 'fail', label: lbl, cls: 'chip-inc' });
    }
    if (pf.statusMode && pf.statusMode !== '진행중') {
      chips.push({ key: 'status', label: `상태: ${pf.statusMode}`, cls: 'chip-inc' });
    }
    if (pf.rightsMode === 'include') {
      [...pf.includedRights].forEach((r) => {
        chips.push({ key: `inc:${r}`, label: `${r} 보기`, cls: 'chip-inc' });
      });
    } else {
      [...pf.excludedRights].forEach((r) => {
        chips.push({ key: `exc:${r}`, label: `${r} 제외`, cls: 'chip-exc' });
      });
    }
    [...pf.selectedLandUseZones].forEach((z) => {
      const lbl = LAND_USE_LABEL_MAP.get(z) || z;
      chips.push({ key: `lu:${z}`, label: `용도: ${lbl}`, cls: 'chip-inc' });
    });
    [...pf.includedRegZones].forEach((z) => {
      const lbl = REG_ZONE_LABEL_MAP.get(z) || z;
      chips.push({ key: `rzinc:${z}`, label: `구역: ${lbl} 포함`, cls: 'chip-inc' });
    });
    [...pf.excludedRegZones].forEach((z) => {
      const lbl = REG_ZONE_LABEL_MAP.get(z) || z;
      chips.push({ key: `rzexc:${z}`, label: `${lbl} 제외`, cls: 'chip-exc' });
    });
    if (pf.minAppraisalMan > 0 || pf.maxAppraisalMan < APPR_MAX) {
      const lo = pf.minAppraisalMan > 0 ? fmtMan(pf.minAppraisalMan) : '0';
      const hi = pf.maxAppraisalMan < APPR_MAX ? fmtMan(pf.maxAppraisalMan) : '무제한';
      chips.push({ key: 'appr', label: `감정가 ${lo}~${hi}`, cls: 'chip-inc' });
    }
    if (pf.minPriceMan > 0 || pf.maxPriceMan < MINP_MAX) {
      const lo = pf.minPriceMan > 0 ? fmtMan(pf.minPriceMan) : '0';
      const hi = pf.maxPriceMan < MINP_MAX ? fmtMan(pf.maxPriceMan) : '무제한';
      chips.push({ key: 'price', label: `최저가 ${lo}~${hi}`, cls: 'chip-inc' });
    }
    if (pf.minLandPy > 0 || pf.maxLandPy < AREA_MAX) {
      const lo = pf.minLandPy > 0 ? `${pf.minLandPy}평` : '0평';
      const hi = pf.maxLandPy < AREA_MAX ? `${pf.maxLandPy}평` : '무제한';
      chips.push({ key: 'land', label: `토지 ${lo}~${hi}`, cls: 'chip-inc' });
    }
    if (pf.minBldgPy > 0 || pf.maxBldgPy < AREA_MAX) {
      const lo = pf.minBldgPy > 0 ? `${pf.minBldgPy}평` : '0평';
      const hi = pf.maxBldgPy < AREA_MAX ? `${pf.maxBldgPy}평` : '무제한';
      chips.push({ key: 'bldg', label: `건물 ${lo}~${hi}`, cls: 'chip-inc' });
    }
    if (pf.shareFilter && pf.shareFilter !== 'all') {
      const lbl = pf.shareFilter === 'exclude_share' ? '지분 제외' : '지분 물건만';
      chips.push({ key: 'share', label: lbl, cls: pf.shareFilter === 'exclude_share' ? 'chip-exc' : 'chip-inc' });
    }
    if (pf.roadStatus) {
      const rOpt = QUICK_ROAD_OPTIONS.find((o) => o.value === pf.roadStatus);
      chips.push({
        key: 'road',
        label: `도로: ${rOpt ? rOpt.label : pf.roadStatus}`,
        cls: pf.roadStatus === 'exclude_blind' ? 'chip-exc' : 'chip-inc',
      });
    }
    if (pf.topoHeight) {
      const thOpt = QUICK_TOPO_HEIGHT_OPTIONS.find((o) => o.value === pf.topoHeight);
      chips.push({
        key: 'topoHeight',
        label: `지형: ${thOpt ? thOpt.label : pf.topoHeight}`,
        cls: pf.topoHeight === 'exclude_steep' ? 'chip-exc' : 'chip-inc',
      });
    }
    if (pf.maxSlopeDeg) {
      chips.push({ key: 'maxSlopeDeg', label: `경사도 ${pf.maxSlopeDeg}°↓`, cls: 'chip-inc' });
    }
    if (pf.topoShape) {
      const tsOpt = QUICK_TOPO_SHAPE_OPTIONS.find((o) => o.value === pf.topoShape);
      chips.push({
        key: 'topoShape',
        label: `형상: ${tsOpt ? tsOpt.label : pf.topoShape}`,
        cls: pf.topoShape === 'exclude_flag' ? 'chip-exc' : 'chip-inc',
      });
    }
    if (pf.source) {
      const sOpt = QUICK_SOURCE_OPTIONS.find((o) => o.value === pf.source);
      chips.push({ key: 'source', label: `출처: ${sOpt ? sOpt.label : pf.source}`, cls: 'chip-inc' });
    }
    if (pf.grades) {
      const gOpt = QUICK_GRADE_OPTIONS.find((o) => o.value === pf.grades);
      chips.push({ key: 'grades', label: `등급: ${gOpt ? gOpt.label : pf.grades}`, cls: 'chip-inc' });
    }
    return chips;
  }

  let _applyTimer = null;

  function buildSnapshot() {
    return {
      region: pf.courtName ? '' : pf.region,
      sigungu: pf.courtName ? '' : pf.sigungu,
      emd: pf.courtName ? '' : pf.emd,
      courtName: pf.courtName,
      propertyTypes: pf.usageSubtypes.slice(),
      failFilter: pf.failFilter,
      statusMode: pf.statusMode,
      specialRightsInclude: pf.rightsMode === 'include' ? [...pf.includedRights] : [],
      excludeRights: pf.rightsMode === 'exclude' ? [...pf.excludedRights] : [],
      includeZones: [...new Set([...pf.selectedLandUseZones, ...pf.includedRegZones])],
      excludeZones: [...pf.excludedRegZones],
      minAppraisal: pf.minAppraisalMan > 0 ? pf.minAppraisalMan * 10000 : '',
      maxAppraisal: pf.maxAppraisalMan < APPR_MAX ? pf.maxAppraisalMan * 10000 : '',
      minPrice: pf.minPriceMan > 0 ? pf.minPriceMan * 10000 : '',
      maxPrice: pf.maxPriceMan < MINP_MAX ? pf.maxPriceMan * 10000 : '',
      minLandPy: pf.minLandPy > 0 ? String(pf.minLandPy) : '',
      maxLandPy: pf.maxLandPy < AREA_MAX ? String(pf.maxLandPy) : '',
      minBldgPy: pf.minBldgPy > 0 ? String(pf.minBldgPy) : '',
      maxBldgPy: pf.maxBldgPy < AREA_MAX ? String(pf.maxBldgPy) : '',
      shareFilter: pf.shareFilter || 'all',
      roadStatus: pf.roadStatus || '',
      topoHeight: pf.topoHeight || '',
      maxSlopeDeg: pf.maxSlopeDeg || '',
      topoShape: pf.topoShape || '',
      source: pf.source || '',
      grades: pf.grades || '',
    };
  }

  function emitApply() {
    if (_applyTimer) {
      clearTimeout(_applyTimer);
      _applyTimer = null;
    }
    if (typeof global.applyPrecisionFilter === 'function') {
      global.applyPrecisionFilter(buildSnapshot());
    }
  }

  function scheduleApply(delayMs) {
    if (_applyTimer) clearTimeout(_applyTimer);
    _applyTimer = setTimeout(() => {
      _applyTimer = null;
      emitApply();
    }, typeof delayMs === 'number' ? delayMs : 70);
  }

  function clearRegionSilent() {
    if (pf.region || pf.sigungu || pf.emd || pf.courtName) {
      pf.region = '';
      pf.sigungu = '';
      pf.emd = '';
      pf.courtName = '';
      render();
    }
  }

  function resetSilent() {
    pf.region = '';
    pf.sigungu = '';
    pf.emd = '';
    pf.courtName = '';
    pf.courtSearch = '';
    pf.usageSubtypes = [];
    pf.failFilter = '';
    pf.statusMode = '진행중';
    pf.rightsMode = 'exclude';
    pf.excludedRights.clear();
    pf.includedRights.clear();
    pf.selectedLandUseZones.clear();
    pf.regZoneMode = 'exclude';
    pf.excludedRegZones.clear();
    pf.includedRegZones.clear();
    pf.minAppraisalMan = 0;
    pf.maxAppraisalMan = APPR_MAX;
    pf.minPriceMan = 0;
    pf.maxPriceMan = MINP_MAX;
    pf.minLandPy = 0;
    pf.maxLandPy = AREA_MAX;
    pf.minBldgPy = 0;
    pf.maxBldgPy = AREA_MAX;
    pf.shareFilter = 'all';
    pf.roadStatus = '';
    pf.topoHeight = '';
    pf.maxSlopeDeg = '';
    pf.topoShape = '';
    pf.source = '';
    pf.grades = '';
    render();
  }

  function resetAll() {
    resetSilent();
    emitApply();
  }

  function syncFromExternal(ext) {
    if (!ext || typeof ext !== 'object') return;
    let changed = false;
    if (ext.shareFilter !== undefined && ext.shareFilter !== pf.shareFilter) {
      pf.shareFilter = ext.shareFilter || 'all';
      changed = true;
    }
    if (ext.roadStatus !== undefined && ext.roadStatus !== pf.roadStatus) {
      pf.roadStatus = ext.roadStatus || '';
      changed = true;
    }
    if (ext.source !== undefined && ext.source !== pf.source) {
      pf.source = ext.source || '';
      changed = true;
    }
    if (ext.grades !== undefined && ext.grades !== pf.grades) {
      pf.grades = ext.grades || '';
      changed = true;
    }
    if (changed) {
      render();
    }
  }

  function removeChipByKey(k) {
    if (!k) return;
    if (k === 'region') { pf.region = ''; pf.sigungu = ''; pf.emd = ''; }
    else if (k === 'court') { pf.courtName = ''; }
    else if (k.startsWith('usage:')) { pf.usageSubtypes = pf.usageSubtypes.filter((x) => x !== k.slice(6)); }
    else if (k === 'fail') { pf.failFilter = ''; }
    else if (k === 'status') { pf.statusMode = '진행중'; }
    else if (k.startsWith('inc:')) { pf.includedRights.delete(k.slice(4)); }
    else if (k.startsWith('exc:')) { pf.excludedRights.delete(k.slice(4)); }
    else if (k.startsWith('lu:')) { pf.selectedLandUseZones.delete(k.slice(3)); }
    else if (k.startsWith('rzinc:')) { pf.includedRegZones.delete(k.slice(6)); }
    else if (k.startsWith('rzexc:')) { pf.excludedRegZones.delete(k.slice(6)); }
    else if (k === 'appr') { pf.minAppraisalMan = 0; pf.maxAppraisalMan = APPR_MAX; }
    else if (k === 'price') { pf.minPriceMan = 0; pf.maxPriceMan = MINP_MAX; }
    else if (k === 'land') { pf.minLandPy = 0; pf.maxLandPy = AREA_MAX; }
    else if (k === 'bldg') { pf.minBldgPy = 0; pf.maxBldgPy = AREA_MAX; }
    else if (k === 'share') { pf.shareFilter = 'all'; }
    else if (k === 'road') { pf.roadStatus = ''; }
    else if (k === 'topoHeight') { pf.topoHeight = ''; }
    else if (k === 'maxSlopeDeg') { pf.maxSlopeDeg = ''; }
    else if (k === 'topoShape') { pf.topoShape = ''; }
    else if (k === 'source') { pf.source = ''; }
    else if (k === 'grades') { pf.grades = ''; }
    render();
    emitApply();
  }

  function renderDualRangeCompact(prefix, title, minVal, maxVal, maxCap, step, unit, ticks, fmtFn) {
    const loPct = Math.max(0, Math.min(100, (minVal / maxCap) * 100));
    const hiPct = Math.max(0, Math.min(100, (maxVal / maxCap) * 100));
    const isDirty = minVal > 0 || maxVal < maxCap;
    return `
      <div class="lfs-range-block pf-range-pane">
        <div class="lfs-range-head">
          <span class="lfs-range-title">${esc(title)}</span>
          <span class="lfs-range-live pf-range-live">${minVal > 0 ? esc(fmtFn(minVal)) : '최소'} ~ ${maxVal < maxCap ? esc(fmtFn(maxVal)) : '무제한'}</span>
          ${isDirty ? `<button type="button" class="lfs-mini-clear" data-pf-subreset="${prefix}">초기화</button>` : ''}
        </div>
        <div class="lfs-range-inputs">
          <div class="lfs-num-wrap">
            <input type="number" class="lfs-num-input" data-pf-num="${prefix}_min" min="0" max="${maxCap}" step="${step}" value="${minVal > 0 ? minVal : ''}" placeholder="최소" />
            <span class="lfs-unit">${esc(unit)}</span>
          </div>
          <span class="lfs-tilde">~</span>
          <div class="lfs-num-wrap">
            <input type="number" class="lfs-num-input" data-pf-num="${prefix}_max" min="0" max="${maxCap}" step="${step}" value="${maxVal < maxCap ? maxVal : ''}" placeholder="무제한" />
            <span class="lfs-unit">${esc(unit)}</span>
          </div>
        </div>
        <div class="pf-dual-slider-wrap lfs-slider-wrap">
          <div class="pf-slider-track">
            <div class="pf-slider-fill" style="left:${loPct}%;width:${Math.max(0, hiPct - loPct)}%;"></div>
          </div>
          <input type="range" class="pf-slider pf-slider-min" data-pf-slide="${prefix}_min" min="0" max="${maxCap}" step="${step}" value="${minVal}" aria-label="${esc(title)} 최소" />
          <input type="range" class="pf-slider pf-slider-max" data-pf-slide="${prefix}_max" min="0" max="${maxCap}" step="${step}" value="${maxVal}" aria-label="${esc(title)} 최대" />
        </div>
        <div class="pf-slider-ticks lfs-ticks">
          ${ticks.map((tk) => `<span>${esc(tk)}</span>`).join('')}
        </div>
      </div>
    `;
  }

  function renderRegionBody() {
    const regions = pf.meta.regions || [];
    const courts = pf.meta.courts || [];
    const selReg = getSelectedRegionObj();
    const sggs = selReg ? (selReg.sigungus || []) : [];
    const selSgg = getSelectedSggObj();
    const emds = selSgg ? (selSgg.emds || []) : [];

    const segBar = `
      <div class="lfs-seg-bar">
        <button type="button" class="lfs-seg-btn ${pf.regionTabMode === 'region' ? 'active' : ''}" data-pf-rmode="region">지역별</button>
        <button type="button" class="lfs-seg-btn ${pf.regionTabMode === 'court' ? 'active' : ''}" data-pf-rmode="court">법원별</button>
      </div>
    `;

    if (pf.regionTabMode === 'court') {
      const q = pf.courtSearch.trim().toLowerCase();
      const filteredCourts = q
        ? courts.filter((c) => String(c.name || '').toLowerCase().includes(q))
        : courts;
      return `
        ${segBar}
        <input type="search" class="lfs-search-input" data-pf-court-search="1" value="${esc(pf.courtSearch)}" placeholder="법원명 검색 (예: 서울중앙, 수원)" autocomplete="off" />
        <div class="lfs-court-list">
          <button type="button" class="lfs-list-item ${!pf.courtName ? 'active' : ''}" data-pf-court="">
            <span>전체 법원</span>
          </button>
          ${filteredCourts.map((c) => `
            <button type="button" class="lfs-list-item ${pf.courtName === c.name ? 'active' : ''}" data-pf-court="${esc(c.name)}">
              <span>${esc(c.name)}</span>
              <span class="lfs-cnt">${Number(c.count || 0).toLocaleString('ko-KR')}</span>
            </button>
          `).join('')}
          ${!filteredCourts.length ? '<div class="lfs-empty-hint">일치하는 법원이 없습니다.</div>' : ''}
        </div>
      `;
    }

    // Quick 시·도 pills — ALL 17 Korean provinces/cities so 경남·경북·강원·충청·전라·제주 are 1-click!
    const ALL_17_SIDOS = [
      '서울', '경기', '인천', '부산', '대구', '대전', '광주', '울산', '세종',
      '강원', '충북', '충남', '전북', '전남', '경북', '경남', '제주',
    ];
    const quickSidos = regions.length
      ? regions.map((r) => r.name)
      : ALL_17_SIDOS;

    return `
      ${segBar}
      <div class="lfs-quick-sidos" role="group" aria-label="빠른 시·도 선택">
        <button type="button" class="lfs-mini-pill ${!pf.region ? 'active' : ''}" data-pf-sido="">전체</button>
        ${quickSidos.map((name) => `
          <button type="button" class="lfs-mini-pill ${pf.region === name ? 'active' : ''}" data-pf-sido="${esc(name)}">${esc(name)}</button>
        `).join('')}
      </div>
      <div class="lfs-cascade-selects">
        <label class="lfs-field">
          <span class="lfs-field-label">1단계 시·도</span>
          <select class="lfs-select" data-pf-select="sido" aria-label="시·도 선택">
            <option value="">전체 시·도</option>
            ${regions.map((r) => `
              <option value="${esc(r.name)}" ${pf.region === r.name ? 'selected' : ''}>${esc(r.name)} (${Number(r.count || 0).toLocaleString('ko-KR')})</option>
            `).join('')}
          </select>
        </label>
        <label class="lfs-field">
          <span class="lfs-field-label">2단계 시·군·구</span>
          <select class="lfs-select" data-pf-select="sgg" aria-label="시·군·구 선택" ${!pf.region ? 'disabled' : ''}>
            <option value="">${pf.region ? `${esc(pf.region)} 전체` : '시·도를 먼저 선택'}</option>
            ${sggs.map((sg) => `
              <option value="${esc(sg.name)}" ${pf.sigungu === sg.name ? 'selected' : ''}>${esc(sg.name)}</option>
            `).join('')}
          </select>
        </label>
        <label class="lfs-field">
          <span class="lfs-field-label">3단계 읍·면·동</span>
          <select class="lfs-select" data-pf-select="emd" aria-label="읍·면·동 선택" ${!pf.sigungu ? 'disabled' : ''}>
            <option value="">${pf.sigungu ? `${esc(pf.sigungu)} 전체` : '시·군·구를 먼저 선택'}</option>
            ${emds.map((em) => `
              <option value="${esc(em)}" ${pf.emd === em ? 'selected' : ''}>${esc(em)}</option>
            `).join('')}
          </select>
        </label>
      </div>
    `;
  }

  function renderUsageBody() {
    const grpObj = USAGE_TREE.find((u) => u.group === pf.activeUsageGroup) || USAGE_TREE[0];
    return `
      <div class="lfs-usage-tabs" role="tablist" aria-label="용도 대분류">
        ${USAGE_TREE.map((u) => {
          const cnt = u.subtypes.filter((st) => pf.usageSubtypes.includes(st)).length;
          return `
            <button type="button" class="lfs-utab ${pf.activeUsageGroup === u.group ? 'active' : ''}" data-pf-ugroup="${esc(u.group)}">
              <span>${esc(u.short)}</span>
              ${cnt > 0 ? `<em class="lfs-utab-cnt">${cnt}</em>` : ''}
            </button>
          `;
        }).join('')}
      </div>
      <div class="lfs-usage-grid">
        ${grpObj.subtypes.map((st) => {
          const isAct = pf.usageSubtypes.includes(st);
          return `<button type="button" class="lfs-usage-pill ${isAct ? 'active' : ''}" data-pf-usub="${esc(st)}">${esc(st)}</button>`;
        }).join('')}
      </div>
      ${pf.usageSubtypes.length ? `
        <div class="lfs-sub-foot">
          <span class="lfs-sub-info">선택됨 ${pf.usageSubtypes.length}개</span>
          <button type="button" class="lfs-mini-clear" data-pf-usage-clear="1">용도 전체해제</button>
        </div>
      ` : ''}
    `;
  }

  function renderFailStatusBody() {
    return `
      <div class="lfs-sub-block">
        <div class="lfs-sub-label">유찰횟수</div>
        <div class="lfs-pill-grid-4">
          ${FAIL_OPTIONS.map((f) => `
            <button type="button" class="lfs-pill-btn ${pf.failFilter === f.value ? 'active' : ''}" data-pf-fail="${esc(f.value)}">${esc(f.label)}</button>
          `).join('')}
        </div>
      </div>
      <div class="lfs-sub-block" style="margin-top:10px;">
        <div class="lfs-sub-label">물건상태</div>
        <div class="lfs-pill-grid-3">
          ${STATUS_OPTIONS.map((s) => `
            <button type="button" class="lfs-pill-btn ${pf.statusMode === s.value ? 'active' : ''}" data-pf-status="${esc(s.value)}">${esc(s.label)}</button>
          `).join('')}
        </div>
      </div>
    `;
  }

  function renderRightsBody() {
    const isInc = pf.rightsMode === 'include';
    const allExcluded = !isInc && ALL_RIGHT_KEYS.every((k) => pf.excludedRights.has(k));
    const allIncluded = isInc && ALL_RIGHT_KEYS.every((k) => pf.includedRights.has(k));

    return `
      <div class="lfs-rights-top">
        <div class="lfs-seg-bar lfs-rights-mode">
          <button type="button" class="lfs-seg-btn ${!isInc ? 'active' : ''}" data-pf-rightsmode="exclude">제외하기</button>
          <button type="button" class="lfs-seg-btn ${isInc ? 'active' : ''}" data-pf-rightsmode="include">선택보기</button>
        </div>
        <div class="lfs-rights-hint">
          ${!isInc
            ? '선택한 권리를 목록에서 <strong>제외</strong>합니다.'
            : '선택한 특수권리 물건만 <strong>모아보기</strong>합니다.'}
        </div>
      </div>

      <div class="lfs-rights-all-row">
        <strong>전체 (19종)</strong>
        <div class="lfs-rp-group">
          <button type="button" class="lfs-rp-btn ${(isInc ? allIncluded : pf.excludedRights.size === 0) ? 'active-view' : ''}" data-pf-rightall="view">보기</button>
          <button type="button" class="lfs-rp-btn ${(isInc ? pf.includedRights.size === 0 : allExcluded) ? 'active-exc' : ''}" data-pf-rightall="exclude">제외</button>
        </div>
      </div>

      <div class="lfs-rights-scroll">
        ${SPECIAL_RIGHT_GROUPS.map((grp) => `
          <div class="lfs-right-cat">${esc(grp.group)} <span>(${grp.items.length})</span></div>
          ${grp.items.map((it) => {
            const isViewOn = isInc ? pf.includedRights.has(it.key) : !pf.excludedRights.has(it.key);
            const isExcOn = isInc ? !pf.includedRights.has(it.key) : pf.excludedRights.has(it.key);
            return `
              <div class="lfs-right-row">
                <span class="lfs-right-name">${esc(it.label)}</span>
                <div class="lfs-rp-group">
                  <button type="button" class="lfs-rp-btn ${isViewOn ? 'active-view' : ''}" data-pf-right="${esc(it.key)}" data-pf-ract="view">보기</button>
                  <button type="button" class="lfs-rp-btn ${isExcOn ? 'active-exc' : ''}" data-pf-right="${esc(it.key)}" data-pf-ract="exclude">제외</button>
                </div>
              </div>
            `;
          }).join('')}
        `).join('')}
      </div>
    `;
  }

  function renderZoningBody() {
    const isIncMode = pf.regZoneMode === 'include';
    const regActiveCount = pf.excludedRegZones.size + pf.includedRegZones.size;
    return `
      <div class="lfs-sub-block">
        <div class="pf-zone-subhead">
          <span class="lfs-sub-label" style="margin-bottom:0;">용도지역 21종 (도시 / 비도시 개별 선택)</span>
          ${pf.selectedLandUseZones.size ? `<button type="button" class="lfs-mini-clear" data-pf-luzone-clear="1">선택해제 (${pf.selectedLandUseZones.size})</button>` : ''}
        </div>
        ${LAND_USE_HIERARCHY.map((tier) => {
          const tierKeys = tier.groups.flatMap((g) => g.items.map((it) => it.key));
          const tierSelCnt = tierKeys.filter((k) => pf.selectedLandUseZones.has(k)).length;
          const allTierSel = tierSelCnt === tierKeys.length && tierKeys.length > 0;
          return `
            <div class="pf-lu-tier-card pf-lu-tier-${tier.tierId}">
              <div class="pf-lu-tier-head">
                <span class="pf-lu-tier-title">${esc(tier.tierLabel)}${tierSelCnt ? ` <em>${tierSelCnt}</em>` : ''}</span>
                <button type="button" class="pf-lu-all-btn ${allTierSel ? 'is-on' : ''}" data-pf-lutier="${esc(tier.tierId)}">${allTierSel ? '전체해제' : '전체선택'}</button>
              </div>
              ${tier.groups.map((grp) => {
                const gKeys = grp.items.map((it) => it.key);
                const allGrpSel = gKeys.every((k) => pf.selectedLandUseZones.has(k));
                return `
                  <div class="pf-lu-subgrp">
                    <div class="pf-lu-subgrp-head">
                      <span>${esc(grp.groupLabel)}</span>
                      ${gKeys.length > 1 ? `<button type="button" class="pf-lu-grp-btn ${allGrpSel ? 'is-on' : ''}" data-pf-lugrp="${esc(grp.groupId)}">${allGrpSel ? '해제' : '전체'}</button>` : ''}
                    </div>
                    <div class="pf-lu-grid pf-lu-cols-${grp.cols}">
                      ${grp.items.map((it) => {
                        const isAct = pf.selectedLandUseZones.has(it.key);
                        return `<button type="button" class="pf-zone-pill pf-lu-pill ${isAct ? 'is-inc' : ''}" data-pf-luzone="${esc(it.key)}" title="${esc(it.full)}">${esc(it.label)}</button>`;
                      }).join('')}
                    </div>
                  </div>
                `;
              }).join('')}
            </div>
          `;
        }).join('')}
      </div>

      <div class="lfs-divider"></div>

      <div class="lfs-sub-block">
        <div class="pf-zone-subhead">
          <span class="lfs-sub-label" style="margin-bottom:0;">용도지구 · 규제구역</span>
          ${regActiveCount ? `<button type="button" class="lfs-mini-clear" data-pf-regzone-clear="1">전체해제 (${regActiveCount})</button>` : ''}
        </div>
        <div class="lfs-seg-bar" style="margin-bottom:6px;">
          <button type="button" class="lfs-seg-btn ${!isIncMode ? 'active' : ''}" data-pf-regzmode="exclude">제외하기</button>
          <button type="button" class="lfs-seg-btn ${isIncMode ? 'active' : ''}" data-pf-regzmode="include">포함보기</button>
        </div>
        <div class="lfs-rights-hint">
          ${!isIncMode
            ? '선택한 규제구역 필지를 <strong>제외</strong>합니다. (VWorld 토지이용계획 실조회 기준)'
            : '선택한 규제·지구 해당 필지만 <strong>포함보기</strong>합니다.'}
        </div>
        <div class="pf-zone-reg-list">
          ${REGULATORY_ZONES.map((z) => {
            const isExc = pf.excludedRegZones.has(z.key);
            const isInc = pf.includedRegZones.has(z.key);
            const stateCls = isExc ? 'is-exc' : (isInc ? 'is-inc' : '');
            const stateTag = isExc
              ? '<span class="pf-zone-state-tag is-exc">제외</span>'
              : (isInc
                  ? '<span class="pf-zone-state-tag is-inc">포함</span>'
                  : `<span class="pf-zone-state-tag is-idle">${!isIncMode ? '제외' : '포함'}</span>`);
            return `
              <button type="button" class="pf-zone-pill pf-zone-reg-pill ${stateCls}" data-pf-regzone="${esc(z.key)}" title="${esc(z.sub ? `${z.label} (${z.sub})` : z.label)}">
                <span class="pf-zone-reg-name">
                  <span>${esc(z.label)}</span>
                  ${z.sub ? `<em class="pf-zone-sub">${esc(z.sub)}</em>` : ''}
                </span>
                ${stateTag}
              </button>
            `;
          }).join('')}
        </div>
      </div>
    `;
  }

  function renderPriceBody() {
    return `
      ${renderDualRangeCompact('appr', '감정가', pf.minAppraisalMan, pf.maxAppraisalMan, APPR_MAX, 500, '만원', ['0원', '5억', '10억', '15억', '무제한'], fmtMan)}
      <div class="lfs-divider"></div>
      ${renderDualRangeCompact('minp', '최저가', pf.minPriceMan, pf.maxPriceMan, MINP_MAX, 500, '만원', ['0원', '2.5억', '5억', '7.5억', '무제한'], fmtMan)}
    `;
  }

  function renderAreaBody() {
    return `
      ${renderDualRangeCompact('land', '토지면적', pf.minLandPy, pf.maxLandPy, AREA_MAX, 5, '평', ['0평', '75평', '150평', '225평', '무제한'], (v) => `${v}평`)}
      <div class="lfs-divider"></div>
      ${renderDualRangeCompact('bldg', '건물면적', pf.minBldgPy, pf.maxBldgPy, AREA_MAX, 5, '평', ['0평', '75평', '150평', '225평', '무제한'], (v) => `${v}평`)}
    `;
  }

  function renderQuickBody() {
    return `
      <div class="lfs-quick-grid">
        <label class="lfs-field">
          <span class="lfs-field-label">지분 필터</span>
          <select class="lfs-select" data-pf-quick="shareFilter" aria-label="지분 필터">
            ${QUICK_SHARE_OPTIONS.map((o) => `<option value="${esc(o.value)}" ${pf.shareFilter === o.value ? 'selected' : ''}>${esc(o.label)}</option>`).join('')}
          </select>
        </label>
        <label class="lfs-field">
          <span class="lfs-field-label">도로접면</span>
          <select class="lfs-select" data-pf-quick="roadStatus" aria-label="도로접면">
            ${QUICK_ROAD_OPTIONS.map((o) => `<option value="${esc(o.value)}" ${pf.roadStatus === o.value ? 'selected' : ''}>${esc(o.label)}</option>`).join('')}
          </select>
        </label>
        <label class="lfs-field">
          <span class="lfs-field-label">⛰️ 산·토지 지형고저</span>
          <select class="lfs-select" data-pf-quick="topoHeight" aria-label="지형고저">
            ${QUICK_TOPO_HEIGHT_OPTIONS.map((o) => `<option value="${esc(o.value)}" ${pf.topoHeight === o.value ? 'selected' : ''}>${esc(o.label)}</option>`).join('')}
          </select>
        </label>
        <label class="lfs-field">
          <span class="lfs-field-label">⛰️ 경사도 상한 (DEM)</span>
          <select class="lfs-select" data-pf-quick="maxSlopeDeg" aria-label="경사도 상한">
            ${QUICK_SLOPE_DEG_OPTIONS.map((o) => `<option value="${esc(o.value)}" ${pf.maxSlopeDeg === o.value ? 'selected' : ''}>${esc(o.label)}</option>`).join('')}
          </select>
        </label>
        <label class="lfs-field">
          <span class="lfs-field-label">📐 필지 형상</span>
          <select class="lfs-select" data-pf-quick="topoShape" aria-label="필지 형상">
            ${QUICK_TOPO_SHAPE_OPTIONS.map((o) => `<option value="${esc(o.value)}" ${pf.topoShape === o.value ? 'selected' : ''}>${esc(o.label)}</option>`).join('')}
          </select>
        </label>
        <label class="lfs-field">
          <span class="lfs-field-label">출처 (경매·공매·파산)</span>
          <select class="lfs-select" data-pf-quick="source" aria-label="출처">
            ${QUICK_SOURCE_OPTIONS.map((o) => `<option value="${esc(o.value)}" ${pf.source === o.value ? 'selected' : ''}>${esc(o.label)}</option>`).join('')}
          </select>
        </label>
        <label class="lfs-field">
          <span class="lfs-field-label">공략등급</span>
          <select class="lfs-select" data-pf-quick="grades" aria-label="공략등급">
            ${QUICK_GRADE_OPTIONS.map((o) => `<option value="${esc(o.value)}" ${pf.grades === o.value ? 'selected' : ''}>${esc(o.label)}</option>`).join('')}
          </select>
        </label>
      </div>
    `;
  }

  function renderActiveChipsMount(chips) {
    const chipsMount = document.getElementById('pfActiveChipsMount');
    if (!chipsMount) return;
    if (!chips.length) {
      chipsMount.classList.add('hidden');
      chipsMount.innerHTML = '';
      return;
    }
    chipsMount.classList.remove('hidden');
    chipsMount.innerHTML = `
      <div class="pf-chips-strip-inner">
        <span class="pf-chips-strip-label">적용 조건 (${chips.length})</span>
        <div class="pf-chips-wrap">
          ${chips.map((c) => `
            <span class="pf-active-chip ${c.cls || ''}">
              <span>${esc(c.label)}</span>
              <button type="button" data-pf-rmchip="${esc(c.key)}" aria-label="${esc(c.label)} 제거">&times;</button>
            </span>
          `).join('')}
        </div>
        <button type="button" class="pf-chips-clear-all" data-pf-reset="1">전체 해제</button>
      </div>
    `;

    chipsMount.querySelectorAll('[data-pf-rmchip]').forEach((b) => {
      b.addEventListener('click', () => removeChipByKey(b.dataset.pfRmchip || ''));
    });
    chipsMount.querySelector('[data-pf-reset]')?.addEventListener('click', resetAll);
  }

  function render() {
    const mount = document.getElementById('precisionFilterMount');
    if (!mount) return;

    const prevScrollEl = mount.querySelector('.lfs-body-scroll');
    const prevScrollTop = prevScrollEl ? prevScrollEl.scrollTop : 0;

    const chips = buildActiveChips();
    const regionActive = Boolean(pf.region || pf.courtName);
    const usageCount = pf.usageSubtypes.length;
    const failStatusActive = Boolean(pf.failFilter || (pf.statusMode && pf.statusMode !== '진행중'));
    const rightsCount = pf.rightsMode === 'include' ? pf.includedRights.size : pf.excludedRights.size;
    const zoningIncCount = pf.selectedLandUseZones.size + pf.includedRegZones.size;
    const zoningExcCount = pf.excludedRegZones.size;
    const zoningTotalCount = zoningIncCount + zoningExcCount;
    const zoningSummaryParts = [];
    if (pf.selectedLandUseZones.size) {
      const luArr = [...pf.selectedLandUseZones].map((k) => LAND_USE_LABEL_MAP.get(k) || k);
      zoningSummaryParts.push(luArr.slice(0, 2).join(', ') + (luArr.length > 2 ? ` 외 ${luArr.length - 2}` : ''));
    }
    if (pf.includedRegZones.size) zoningSummaryParts.push(`구역 ${pf.includedRegZones.size}종 포함`);
    if (pf.excludedRegZones.size) zoningSummaryParts.push(`규제 ${pf.excludedRegZones.size}종 제외`);
    const priceActive = pf.minAppraisalMan > 0 || pf.maxAppraisalMan < APPR_MAX || pf.minPriceMan > 0 || pf.maxPriceMan < MINP_MAX;
    const areaActive = pf.minLandPy > 0 || pf.maxLandPy < AREA_MAX || pf.minBldgPy > 0 || pf.maxBldgPy < AREA_MAX;
    const quickCount = (pf.shareFilter !== 'all' ? 1 : 0) + (pf.roadStatus ? 1 : 0) + (pf.topoHeight ? 1 : 0) + (pf.maxSlopeDeg ? 1 : 0) + (pf.topoShape ? 1 : 0) + (pf.source ? 1 : 0) + (pf.grades ? 1 : 0);

    const sections = [
      {
        id: 'region',
        icon: '📍',
        title: '지역·법원',
        badge: regionActive ? '<em class="lfs-dot" aria-label="선택됨">●</em>' : '',
        summary: pf.courtName || [pf.region, pf.sigungu, pf.emd].filter(Boolean).join(' '),
        bodyFn: renderRegionBody,
      },
      {
        id: 'usage',
        icon: '🏢',
        title: '용도 (세부종목)',
        badge: usageCount ? `<em class="lfs-cnt-badge">${usageCount}</em>` : '',
        summary: usageCount ? pf.usageSubtypes.slice(0, 2).join(', ') + (usageCount > 2 ? ` 외 ${usageCount - 2}` : '') : '',
        bodyFn: renderUsageBody,
      },
      {
        id: 'failStatus',
        icon: '🔨',
        title: '유찰횟수 · 물건상태',
        badge: failStatusActive ? '<em class="lfs-dot" aria-label="선택됨">●</em>' : '',
        summary: [
          pf.failFilter ? (pf.failFilter === '0' ? '신건' : `유찰${pf.failFilter}`) : '',
          pf.statusMode !== '진행중' ? pf.statusMode : '',
        ].filter(Boolean).join(' · '),
        bodyFn: renderFailStatusBody,
      },
      {
        id: 'rights',
        icon: '⚖️',
        title: '특수권리 (19종)',
        badge: rightsCount
          ? `<em class="lfs-cnt-badge ${pf.rightsMode === 'exclude' ? 'is-red' : ''}">${rightsCount}</em>`
          : '',
        summary: rightsCount ? (pf.rightsMode === 'exclude' ? `${rightsCount}종 제외` : `${rightsCount}종 선택`) : '',
        bodyFn: renderRightsBody,
      },
      {
        id: 'zoning',
        icon: '🗺',
        title: '용도지역 · 규제구역',
        badge: zoningTotalCount
          ? `<em class="lfs-cnt-badge ${zoningExcCount > 0 && zoningIncCount === 0 ? 'is-red' : ''}">${zoningTotalCount}</em>`
          : '',
        summary: zoningSummaryParts.join(' · '),
        bodyFn: renderZoningBody,
      },
      {
        id: 'price',
        icon: '💰',
        title: '감정가 / 최저가',
        badge: priceActive ? '<em class="lfs-dot" aria-label="선택됨">●</em>' : '',
        summary: '',
        bodyFn: renderPriceBody,
      },
      {
        id: 'area',
        icon: '📐',
        title: '토지 / 건물면적 (평)',
        badge: areaActive ? '<em class="lfs-dot" aria-label="선택됨">●</em>' : '',
        summary: '',
        bodyFn: renderAreaBody,
      },
      {
        id: 'quick',
        icon: '⛰️',
        title: '지분 · 도로 · 경사도 · 형상',
        badge: quickCount ? `<em class="lfs-cnt-badge">${quickCount}</em>` : '',
        summary: '',
        bodyFn: renderQuickBody,
      },
    ];

    mount.innerHTML = `
      <div class="lfs-shell ${pf.mobileOpen ? 'is-mobile-open' : ''}">
        <div class="lfs-header">
          <div class="lfs-header-left">
            <span class="lfs-title">상세 검색 필터</span>
            ${chips.length ? `<span class="lfs-total-badge">${chips.length}</span>` : ''}
          </div>
          <div class="lfs-header-right">
            <button type="button" class="lfs-expand-all-btn" data-pf-toggle-all="1" title="섹션 전체 펼치기/접기">
              ${pf.openSections.size >= sections.length ? '모두 접기' : '모두 펼치기'}
            </button>
            <button type="button" class="lfs-mobile-toggle" data-pf-mobile-toggle="1" aria-expanded="${pf.mobileOpen ? 'true' : 'false'}">
              ${pf.mobileOpen ? '필터 닫기 ▲' : '필터 열기 ▼'}
            </button>
          </div>
        </div>

        <div class="lfs-top-share-bar" role="group" aria-label="공유지분 빠른 필터">
          <span class="lfs-top-share-lbl">지분</span>
          <button type="button" class="lfs-top-share-btn ${pf.shareFilter === 'all' ? 'is-on' : ''}" data-pf-top-share="all">전체</button>
          <button type="button" class="lfs-top-share-btn ${pf.shareFilter === 'exclude_share' ? 'is-exc' : ''}" data-pf-top-share="exclude_share">🚫 지분제외</button>
          <button type="button" class="lfs-top-share-btn ${pf.shareFilter === 'share_only' ? 'is-only' : ''}" data-pf-top-share="share_only">🔴 지분만</button>
        </div>

        <div class="lfs-body-scroll">
          ${sections.map((sec) => {
            const isOpen = pf.openSections.has(sec.id);
            return `
              <div class="lfs-acc-section ${isOpen ? 'is-open' : ''}" data-sec-id="${sec.id}">
                <button type="button" class="lfs-acc-head" data-pf-sec-toggle="${sec.id}" aria-expanded="${isOpen ? 'true' : 'false'}">
                  <span class="lfs-acc-title-wrap">
                    <span class="lfs-acc-icon" aria-hidden="true">${sec.icon}</span>
                    <span class="lfs-acc-title">${esc(sec.title)}</span>
                    ${sec.badge}
                  </span>
                  <span class="lfs-acc-chevron">${isOpen ? '▴' : '▾'}</span>
                </button>
                ${(!isOpen && sec.summary) ? `<div class="lfs-acc-preview">${esc(sec.summary)}</div>` : ''}
                ${isOpen ? `<div class="lfs-acc-body">${sec.bodyFn()}</div>` : ''}
              </div>
            `;
          }).join('')}
        </div>

        <div class="lfs-footer">
          <button type="button" class="lfs-btn-reset" data-pf-reset="1">초기화</button>
          <button type="button" class="lfs-btn-search" data-pf-apply="1">검색하기</button>
        </div>
      </div>
    `;

    const nextScrollEl = mount.querySelector('.lfs-body-scroll');
    if (nextScrollEl && prevScrollTop > 0) {
      nextScrollEl.scrollTop = prevScrollTop;
    }

    renderActiveChipsMount(chips);
    bindEvents(mount);
  }

  function bindEvents(mount) {
    mount.querySelector('[data-pf-mobile-toggle]')?.addEventListener('click', () => {
      pf.mobileOpen = !pf.mobileOpen;
      render();
    });

    mount.querySelector('[data-pf-toggle-all]')?.addEventListener('click', () => {
      const allIds = ['region', 'usage', 'failStatus', 'rights', 'zoning', 'price', 'area', 'quick'];
      if (pf.openSections.size >= allIds.length) {
        pf.openSections = new Set(['region', 'usage']);
      } else {
        pf.openSections = new Set(allIds);
      }
      render();
    });

    mount.querySelectorAll('[data-pf-sec-toggle]').forEach((b) => {
      b.addEventListener('click', () => {
        const id = b.dataset.pfSecToggle;
        if (pf.openSections.has(id)) pf.openSections.delete(id);
        else pf.openSections.add(id);
        render();
      });
    });

    // Region / Court mode
    mount.querySelectorAll('[data-pf-rmode]').forEach((b) => {
      b.addEventListener('click', () => {
        pf.regionTabMode = b.dataset.pfRmode;
        render();
      });
    });

    mount.querySelectorAll('[data-pf-sido]').forEach((b) => {
      b.addEventListener('click', () => {
        pf.region = b.dataset.pfSido || '';
        pf.sigungu = '';
        pf.emd = '';
        pf.courtName = '';
        render();
        scheduleApply(50);
      });
    });

    mount.querySelector('[data-pf-select="sido"]')?.addEventListener('change', (e) => {
      pf.region = e.target.value || '';
      pf.sigungu = '';
      pf.emd = '';
      pf.courtName = '';
      render();
      scheduleApply(50);
    });

    mount.querySelector('[data-pf-select="sgg"]')?.addEventListener('change', (e) => {
      pf.sigungu = e.target.value || '';
      pf.emd = '';
      render();
      scheduleApply(50);
    });

    mount.querySelector('[data-pf-select="emd"]')?.addEventListener('change', (e) => {
      pf.emd = e.target.value || '';
      render();
      scheduleApply(50);
    });

    const courtSearchEl = mount.querySelector('[data-pf-court-search]');
    if (courtSearchEl) {
      courtSearchEl.addEventListener('input', (e) => {
        const pos = e.target.selectionStart || 0;
        pf.courtSearch = e.target.value || '';
        render();
        const nextInp = mount.querySelector('[data-pf-court-search]');
        if (nextInp) {
          nextInp.focus();
          try { nextInp.setSelectionRange(pos, pos); } catch { /* noop */ }
        }
      });
    }

    mount.querySelectorAll('[data-pf-court]').forEach((b) => {
      b.addEventListener('click', () => {
        pf.courtName = b.dataset.pfCourt || '';
        if (pf.courtName) {
          pf.region = '';
          pf.sigungu = '';
          pf.emd = '';
        }
        render();
        scheduleApply(50);
      });
    });

    // Usage
    mount.querySelectorAll('[data-pf-ugroup]').forEach((b) => {
      b.addEventListener('click', () => {
        pf.activeUsageGroup = b.dataset.pfUgroup;
        render();
      });
    });

    mount.querySelectorAll('[data-pf-usage-clear]').forEach((b) => {
      b.addEventListener('click', () => {
        pf.usageSubtypes = [];
        render();
        scheduleApply(60);
      });
    });

    mount.querySelectorAll('[data-pf-usub]').forEach((b) => {
      b.addEventListener('click', () => {
        const st = b.dataset.pfUsub;
        const idx = pf.usageSubtypes.indexOf(st);
        if (idx >= 0) pf.usageSubtypes.splice(idx, 1);
        else pf.usageSubtypes.push(st);
        render();
        scheduleApply(100);
      });
    });

    // Fail / Status
    mount.querySelectorAll('[data-pf-fail]').forEach((b) => {
      b.addEventListener('click', () => {
        pf.failFilter = b.dataset.pfFail || '';
        render();
        scheduleApply(60);
      });
    });

    mount.querySelectorAll('[data-pf-status]').forEach((b) => {
      b.addEventListener('click', () => {
        pf.statusMode = b.dataset.pfStatus || '진행중';
        render();
        scheduleApply(60);
      });
    });

    // Special Rights (19 items)
    mount.querySelectorAll('[data-pf-rightsmode]').forEach((b) => {
      b.addEventListener('click', () => {
        pf.rightsMode = b.dataset.pfRightsmode;
        render();
        if (pf.includedRights.size > 0 || pf.excludedRights.size > 0) scheduleApply(80);
      });
    });

    mount.querySelectorAll('[data-pf-rightall]').forEach((b) => {
      b.addEventListener('click', () => {
        const act = b.dataset.pfRightall;
        if (pf.rightsMode === 'exclude') {
          if (act === 'view') pf.excludedRights.clear();
          else ALL_RIGHT_KEYS.forEach((k) => pf.excludedRights.add(k));
        } else {
          if (act === 'view') ALL_RIGHT_KEYS.forEach((k) => pf.includedRights.add(k));
          else pf.includedRights.clear();
        }
        render();
        scheduleApply(80);
      });
    });

    mount.querySelectorAll('[data-pf-right]').forEach((b) => {
      b.addEventListener('click', () => {
        const key = b.dataset.pfRight;
        const act = b.dataset.pfRact;
        if (pf.rightsMode === 'exclude') {
          if (act === 'exclude') pf.excludedRights.add(key);
          else pf.excludedRights.delete(key);
        } else {
          if (act === 'view') pf.includedRights.add(key);
          else pf.includedRights.delete(key);
        }
        render();
        scheduleApply(80);
      });
    });

    // Top quick share filter bar (instant apply!)
    mount.querySelectorAll('[data-pf-top-share]').forEach((b) => {
      b.addEventListener('click', () => {
        pf.shareFilter = b.dataset.pfTopShare || 'all';
        render();
        emitApply();
      });
    });

    // Zoning & Regulatory Districts
    mount.querySelectorAll('[data-pf-lutier]').forEach((b) => {
      b.addEventListener('click', () => {
        const tierId = b.dataset.pfLutier;
        const tierObj = LAND_USE_HIERARCHY.find((t) => t.tierId === tierId);
        if (!tierObj) return;
        const keys = tierObj.groups.flatMap((g) => g.items.map((it) => it.key));
        const allOn = keys.every((k) => pf.selectedLandUseZones.has(k));
        keys.forEach((k) => {
          if (allOn) pf.selectedLandUseZones.delete(k);
          else pf.selectedLandUseZones.add(k);
        });
        render();
        scheduleApply(100);
      });
    });

    mount.querySelectorAll('[data-pf-lugrp]').forEach((b) => {
      b.addEventListener('click', () => {
        const grpId = b.dataset.pfLugrp;
        const grpObj = LAND_USE_HIERARCHY.flatMap((t) => t.groups).find((g) => g.groupId === grpId);
        if (!grpObj) return;
        const keys = grpObj.items.map((it) => it.key);
        const allOn = keys.every((k) => pf.selectedLandUseZones.has(k));
        keys.forEach((k) => {
          if (allOn) pf.selectedLandUseZones.delete(k);
          else pf.selectedLandUseZones.add(k);
        });
        render();
        scheduleApply(100);
      });
    });

    mount.querySelectorAll('[data-pf-luzone]').forEach((b) => {
      b.addEventListener('click', () => {
        const key = b.dataset.pfLuzone;
        if (!key) return;
        if (pf.selectedLandUseZones.has(key)) pf.selectedLandUseZones.delete(key);
        else pf.selectedLandUseZones.add(key);
        render();
        scheduleApply(100);
      });
    });

    mount.querySelector('[data-pf-luzone-clear]')?.addEventListener('click', () => {
      pf.selectedLandUseZones.clear();
      render();
      scheduleApply(60);
    });

    mount.querySelectorAll('[data-pf-regzmode]').forEach((b) => {
      b.addEventListener('click', () => {
        pf.regZoneMode = b.dataset.pfRegzmode === 'include' ? 'include' : 'exclude';
        render();
      });
    });

    mount.querySelectorAll('[data-pf-regzone]').forEach((b) => {
      b.addEventListener('click', () => {
        const key = b.dataset.pfRegzone;
        if (!key) return;
        if (pf.regZoneMode === 'include') {
          if (pf.includedRegZones.has(key)) {
            pf.includedRegZones.delete(key);
          } else {
            pf.includedRegZones.add(key);
            pf.excludedRegZones.delete(key);
          }
        } else {
          if (pf.excludedRegZones.has(key)) {
            pf.excludedRegZones.delete(key);
          } else {
            pf.excludedRegZones.add(key);
            pf.includedRegZones.delete(key);
          }
        }
        render();
        scheduleApply(100);
      });
    });

    mount.querySelector('[data-pf-regzone-clear]')?.addEventListener('click', () => {
      pf.excludedRegZones.clear();
      pf.includedRegZones.clear();
      render();
      scheduleApply(60);
    });

    // Dual range sliders + number inputs
    function setRange(prefix, bound, val) {
      const n = Math.max(0, Number(val || 0));
      if (prefix === 'appr') {
        if (bound === 'min') pf.minAppraisalMan = Math.min(n, pf.maxAppraisalMan);
        else pf.maxAppraisalMan = Math.max(n || APPR_MAX, pf.minAppraisalMan);
      } else if (prefix === 'minp') {
        if (bound === 'min') pf.minPriceMan = Math.min(n, pf.maxPriceMan);
        else pf.maxPriceMan = Math.max(n || MINP_MAX, pf.minPriceMan);
      } else if (prefix === 'land') {
        if (bound === 'min') pf.minLandPy = Math.min(n, pf.maxLandPy);
        else pf.maxLandPy = Math.max(n || AREA_MAX, pf.minLandPy);
      } else if (prefix === 'bldg') {
        if (bound === 'min') pf.minBldgPy = Math.min(n, pf.maxBldgPy);
        else pf.maxBldgPy = Math.max(n || AREA_MAX, pf.minBldgPy);
      }
      render();
      scheduleApply(180);
    }

    mount.querySelectorAll('[data-pf-slide]').forEach((inp) => {
      inp.addEventListener('input', () => {
        const [prefix, bound] = inp.dataset.pfSlide.split('_');
        const pane = inp.closest('.pf-range-pane');
        if (!pane) return;
        const minEl = pane.querySelector(`[data-pf-slide="${prefix}_min"]`);
        const maxEl = pane.querySelector(`[data-pf-slide="${prefix}_max"]`);
        if (!minEl || !maxEl) return;
        let lo = Number(minEl.value || 0);
        let hi = Number(maxEl.value || 0);
        if (bound === 'min' && lo > hi) { lo = hi; minEl.value = String(lo); }
        if (bound === 'max' && hi < lo) { hi = lo; maxEl.value = String(hi); }
        const cap = prefix === 'appr' ? APPR_MAX : (prefix === 'minp' ? MINP_MAX : AREA_MAX);
        const fill = pane.querySelector('.pf-slider-fill');
        if (fill) {
          fill.style.left = `${(lo / cap) * 100}%`;
          fill.style.width = `${Math.max(0, ((hi - lo) / cap) * 100)}%`;
        }
        const numMin = pane.querySelector(`[data-pf-num="${prefix}_min"]`);
        const numMax = pane.querySelector(`[data-pf-num="${prefix}_max"]`);
        if (numMin) numMin.value = lo > 0 ? String(lo) : '';
        if (numMax) numMax.value = hi < cap ? String(hi) : '';
        const liveEl = pane.querySelector('.pf-range-live');
        if (liveEl) {
          const fmt = (prefix === 'appr' || prefix === 'minp') ? fmtMan : (v) => `${v}평`;
          liveEl.textContent = `${lo > 0 ? fmt(lo) : '최소'} ~ ${hi < cap ? fmt(hi) : '무제한'}`;
        }
      });
      inp.addEventListener('change', () => {
        const [prefix, bound] = inp.dataset.pfSlide.split('_');
        setRange(prefix, bound, inp.value);
      });
    });

    mount.querySelectorAll('[data-pf-num]').forEach((inp) => {
      inp.addEventListener('change', () => {
        const [prefix, bound] = inp.dataset.pfNum.split('_');
        const raw = inp.value.trim();
        if (bound === 'max' && raw === '') {
          const cap = prefix === 'appr' ? APPR_MAX : (prefix === 'minp' ? MINP_MAX : AREA_MAX);
          setRange(prefix, 'max', cap);
        } else {
          setRange(prefix, bound, raw === '' ? 0 : Number(raw));
        }
      });
    });

    mount.querySelectorAll('[data-pf-subreset]').forEach((b) => {
      b.addEventListener('click', () => {
        const p = b.dataset.pfSubreset;
        if (p === 'appr') { pf.minAppraisalMan = 0; pf.maxAppraisalMan = APPR_MAX; }
        else if (p === 'minp') { pf.minPriceMan = 0; pf.maxPriceMan = MINP_MAX; }
        else if (p === 'land') { pf.minLandPy = 0; pf.maxLandPy = AREA_MAX; }
        else if (p === 'bldg') { pf.minBldgPy = 0; pf.maxBldgPy = AREA_MAX; }
        render();
        scheduleApply(60);
      });
    });

    // Section 7 quick selects
    mount.querySelectorAll('[data-pf-quick]').forEach((sel) => {
      sel.addEventListener('change', () => {
        const key = sel.dataset.pfQuick;
        if (key === 'shareFilter') pf.shareFilter = sel.value || 'all';
        else if (key === 'roadStatus') pf.roadStatus = sel.value || '';
        else if (key === 'topoHeight') pf.topoHeight = sel.value || '';
        else if (key === 'maxSlopeDeg') pf.maxSlopeDeg = sel.value || '';
        else if (key === 'topoShape') pf.topoShape = sel.value || '';
        else if (key === 'source') pf.source = sel.value || '';
        else if (key === 'grades') pf.grades = sel.value || '';
        render();
        scheduleApply(50);
      });
    });

    // Footer Reset / Apply
    mount.querySelector('[data-pf-reset]')?.addEventListener('click', resetAll);
    mount.querySelector('[data-pf-apply]')?.addEventListener('click', () => {
      pf.mobileOpen = false;
      render();
      emitApply();
    });
  }

  async function init() {
    render();
    if (!pf.metaLoaded) {
      try {
        const resp = await fetch('/api/filters/meta');
        if (resp.ok) {
          pf.meta = await resp.json();
          pf.metaLoaded = true;
          render();
        }
      } catch {
        // Non-fatal fallback
      }
    }
  }

  global.PrecisionFilterUI = {
    init: init,
    reset: resetAll,
    resetSilent: resetSilent,
    render: render,
    getSnapshot: buildSnapshot,
    applyNow: emitApply,
    clearRegionSilent: clearRegionSilent,
    syncFromExternal: syncFromExternal,
    setCollapsed: (flag) => { pf.mobileOpen = !flag; render(); },
  };
})(window);
