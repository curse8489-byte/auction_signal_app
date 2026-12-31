/* ==========================================================================
   부동산 경공매 전권리 공략 시그널 — Clean White Auction Portal Logic (Vanilla JS)
   ========================================================================== */

(() => {
  'use strict';

  const OPEN_LAW_MCP_DEFAULT = 'https://www.law.go.kr/lawmcp';
  function getLocalTodayStr() {
    const now = new Date();
    const y = now.getFullYear();
    const m = String(now.getMonth() + 1).padStart(2, '0');
    const d = String(now.getDate()).padStart(2, '0');
    return `${y}-${m}-${d}`;
  }
  const TODAY_STR = getLocalTodayStr();
  const FAV_MENU_STORAGE_KEY = 'madang_fav_menus_v1';
  const MAP_PRESETS_STORAGE_KEY = 'madang_map_presets_v1';
  const PYEONG_TO_M2 = 3.3058;
  const REPORT_DOC_TYPES = [
    '매각기일공고문',
    '매각물건명세서',
    '감정평가서',
    '현황조사서',
    '등기부등본',
    '전입세대열람원',
    '건축물대장',
    '세대평면도',
  ];
  const REPORT_TOOL_TYPES = [
    { key: '예상배당표', label: '예상배당표' },
    { key: '수익률분석', label: '수익률분석' },
    { key: '입찰가분석', label: '입찰가분석' },
    { key: '조회수분석', label: '조회수분석' },
  ];
  const REGION_PRESETS = {
    '수도권': { lat: 37.48, lng: 127.02, zoom: 10 },
    '서울': { lat: 37.5665, lng: 126.9780, zoom: 11 },
    '경기': { lat: 37.4138, lng: 127.5183, zoom: 10 },
    '충청': { lat: 36.6588, lng: 126.9728, zoom: 9 },
    '부산': { lat: 35.1796, lng: 129.0756, zoom: 11 },
    '제주': { lat: 33.4996, lng: 126.5312, zoom: 10 },
  };
  const KOREA_BOUNDS = { minLat: 33.05, maxLat: 38.65, minLng: 125.6, maxLng: 129.7 };
  const HOLIDAYS = new Set([
    '2026-01-01', '2026-03-01', '2026-05-05', '2026-06-06',
    '2026-08-15', '2026-10-03', '2026-10-09', '2026-12-25',
    '2027-01-01',
  ]);
  const WEEKDAYS_KO = ['일', '월', '화', '수', '목', '금', '토'];

  const FALLBACK_RIGHTS_META = [
    { name: '유치권', category: '권리분석', description: '공사대금 등 채권 확보를 위해 점유를 주장하는 권리. 경매개시결정 이전 점유 개시 및 채권 실재 여부가 핵심 공략 포인트입니다.' },
    { name: '법정지상권', category: '권리분석', description: '토지와 건물 소유자가 달라질 때 건물 소유를 위해 인정되는 지상권. 근저당 설정 당시 건물 존재·동일 소유자 여부가 관건입니다.' },
    { name: '지분', category: '권리분석', description: '부동산의 일부 지분만 매각되는 물건. 공유물분할청구·지분 매수 협상·부당이득반환청구로 수익화할 수 있습니다.' },
    { name: '선순위임차인', category: '권리분석', description: '말소기준권리보다 먼저 대항력을 갖춘 임차인. 배당요구 여부·가장임차인 정황·보증금 인수액을 반드시 확인해야 합니다.' },
    { name: '선순위가등기', category: '권리분석', description: '말소기준권리보다 앞선 소유권이전청구권 가등기. 담보가등기 여부와 매매예약 완결권 제척기간(10년) 도과 여부가 핵심입니다.' },
    { name: '선순위가처분', category: '권리분석', description: '말소기준권리보다 앞선 처분금지가처분. 본안소송 승패에 따라 낙찰자 소유권이 좌우되므로 피보전권리 및 소송기록 열람이 필수입니다.' },
    { name: '대지권미등기·별도등기', category: '물건·인허가', description: '집합건물에서 대지권 등기가 누락되거나 토지에 별도등기가 있는 경우. 대지권 취득 가능성과 별도등기 인수·말소 여부를 확인해야 합니다.' },
    { name: '위반건축물', category: '물건·인허가', description: '건축법 위반으로 건축물대장에 등재된 물건. 이행강제금 부과 내역·원상복구 비용·대출 제한 여부를 사전 산정해야 합니다.' },
    { name: '농취증·맹지', category: '물건·인허가', description: '농지취득자격증명 제출이 필요하거나 도로에 접하지 않은 맹지 물건. 지자체 농취증 발급 가능성 및 주위토지통행권 확인이 필수입니다.' },
    { name: '분묘기지권·제시외', category: '물건·인허가', description: '토지 내 분묘가 있거나 감정평가 외 제시외 건물이 존재하는 물건. 분묘 설치 시기(2001년 기준)와 제시외 매각 포함 여부를 확인하세요.' },
    { name: '당해세·공매특수', category: '공매·절차', description: '온비드 공매 특유의 당해세 우선변제·체납처분·임차인 인수 조건. 배분요구종기와 공매재산명세서 인수사항 확인이 필수입니다.' },
    { name: '재매각·명도리스크', category: '공매·절차', description: '이전 낙찰자 대금 미납으로 재매각되거나 명도 난이도가 높은 물건. 매수신청보증금 상향(20%) 및 명도 비용·기간을 사전 반영하세요.' },
  ];

  const state = {
    activeTab: 'search', // 'search' | 'map' | 'redev' | 'calendar' | 'new' | 'favorites'
    previousViewTab: 'search',
    previousScrollY: 0,
    detailOpen: false,
    nlQuery: '',
    parsedQuery: null,

    // Explicit UI filters (default grades='' so A,B,C all show and NL search never hides C-grade!)
    grades: '',
    specialRight: '',
    shareFilter: 'all',
    farmlandCert: '',
    roadStatus: '',
    propertyType: '',
    minPrice: '',
    maxPrice: '',
    minAppraisal: '',
    maxAppraisal: '',
    minLandPy: '',
    maxLandPy: '',
    minBldgPy: '',
    maxBldgPy: '',
    usageGroup: '',
    failFilter: '', // '' | '0' | '1' | '2' | '3' | '4' | '5+'
    requireRoadAccess: false,
    region: '',
    sigungu: '',
    emd: '',
    source: '',
    excludeRights: [],
    includeZones: [],
    excludeZones: [],
    topoHeight: '',
    topoShape: '',
    maxSlopeDeg: '',
    permitBlueprint: null,
    lawAliasesResolved: [],
    permitStats: null,
    permitCardCollapsed: false,
    statusMode: '진행중',
    onlyRealEstate: true,
    onlyActive: true,
    safetyModeOverride: '',
    sortBy: 'grade_price',

    // Calendar drill-down filters
    saleDate: '',
    courtName: '',

    // Map quick status filter ('', '진행중', '신건') & cluster mode
    mapStatusFilter: '',
    forceClusterMode: null, // null=auto(zoom<=9), true=forced cluster, false=forced pins
    mapSelectedId: null,
    leafletMap: null,
    leafletMarkersLayer: null,
    detailMiniMap: null,
    missgoFullMap: null,
    missgoMiniMap: null,
    lastRelaxed: false,
    lastRelaxedNote: '',
    enricher: { running: false, pollTimer: null },
    offlineMapState: { scale: 1, tx: 0, ty: 0, dragging: false, startX: 0, startY: 0 },

    // Data
    _loadSeq: 0,
    _loadAbortCtrl: null,
    _autoCourtDocTried: new Set(),
    _autoCourtDocInFlight: new Set(),
    properties: [],
    totalCount: 0,
    totalPages: 1,
    pageSize: 20,
    currentPage: 1,
    lastFunnel: null,
    lastEffectiveFilters: null,
    selectedId: null,
    selectedDetail: null,
    openLawMcpUrl: OPEN_LAW_MCP_DEFAULT,
    rightsMeta: [...FALLBACK_RIGHTS_META],
    rightsMap: new Map(FALLBACK_RIGHTS_META.map((r) => [r.name, r])),

    // Calendar view state (dynamic real-time month)
    calYear: new Date().getFullYear(),
    calMonth: new Date().getMonth() + 1,
    calSelectedDate: TODAY_STR,
    calMode: 'court', // 'court' | 'region'
    calData: null,

    // Feature D: 재개발·재건축 Theme Tab state
    redev: {
      source: '',
      region: '서울',
      projectType: '',
      stage: '',
      zoneSearch: '',
      onlyWithItems: false,
      showNames: true,
      selectedZoneId: '',
      zones: [],
      districts: [],
      items: [],
      totalItems: 0,
    },

    // Unified Report & Photo Lightbox state
    lightbox: {
      open: false,
      mode: 'photo', // 'photo' | 'map' | 'doc'
      docType: '매각물건명세서',
      docIndex: 0,
      propId: null,
      prop: null,
      photos: [],
      photoMeta: [],
      scenePhotos: [],
      mapPhotos: [],
      otherPhotos: [],
      activeCategoryTab: 'scene',
      showOtherPhotos: false,
      index: 0,
      zoom: 1.0,
      inlineMap: null,
    },

    // Real-Time Auto-Watch state
    autoWatch: {
      initialized: false,
      running: false,
      watchDownloads: false,
      totalAutoImported: 0,
      pollTimer: null,
    },
  };

  // DOM References
  const el = {
    brandHomeLink: document.getElementById('brandHomeLink'),
    navTabs: document.querySelectorAll('.nav-tab[data-tab]'),
    favTabCount: document.getElementById('favTabCount'),
    closedTabCount: document.getElementById('closedTabCount'),
    closedQuickCount: document.getElementById('closedQuickCount'),
    closedArchiveBanner: document.getElementById('closedArchiveBanner'),
    btnSyncOnbidClosed: document.getElementById('btnSyncOnbidClosed'),
    btnBackToActiveFromClosed: document.getElementById('btnBackToActiveFromClosed'),
    btnJumpClosedTab: document.getElementById('btnJumpClosedTab'),
    chkOnlyActiveWrap: document.getElementById('chkOnlyActiveWrap'),

    searchView: document.getElementById('searchView'),
    mapView: document.getElementById('mapView'),
    redevSection: document.getElementById('redevSection'),
    calendarView: document.getElementById('calendarView'),
    detailPageView: document.getElementById('detailPageView'),
    btnBackFromDetail: document.getElementById('btnBackFromDetail'),
    detailBreadcrumb: document.getElementById('detailBreadcrumb'),
    detailPageBody: document.getElementById('detailPageBody'),

    // Map DOM
    mapCanvas: document.getElementById('mapCanvas'),
    mapSearchForm: document.getElementById('mapSearchForm'),
    mapSearchInput: document.getElementById('mapSearchInput'),
    btnMapSearch: document.getElementById('btnMapSearch'),
    btnOpenMapFilter: document.getElementById('btnOpenMapFilter'),
    mapFilterBadge: document.getElementById('mapFilterBadge'),
    btnMapReset: document.getElementById('btnMapReset'),
    mapQuickFilters: document.getElementById('mapQuickFilters'),
    mapResultCount: document.getElementById('mapResultCount'),
    mapEngineBadge: document.getElementById('mapEngineBadge'),
    btnToggleCluster: document.getElementById('btnToggleCluster'),
    btnMapFitBounds: document.getElementById('btnMapFitBounds'),
    btnMapToList: document.getElementById('btnMapToList'),
    mapPreviewCard: document.getElementById('mapPreviewCard'),
    mapRegionBtns: document.querySelectorAll('.map-region-btn[data-region-jump]'),

    // Map Filter Drawer DOM
    mapFilterDrawer: document.getElementById('mapFilterDrawer'),
    btnCloseMapFilter: document.getElementById('btnCloseMapFilter'),
    btnSaveMapPreset: document.getElementById('btnSaveMapPreset'),
    mapSavedPresets: document.getElementById('mapSavedPresets'),
    mfUsageGroup: document.getElementById('mfUsageGroup'),
    mfFailGroup: document.getElementById('mfFailGroup'),
    mfMinPriceLabel: document.getElementById('mfMinPriceLabel'),
    mfMinPriceInput: document.getElementById('mfMinPriceInput'),
    mfMaxPriceInput: document.getElementById('mfMaxPriceInput'),
    mfMinPriceSlider: document.getElementById('mfMinPriceSlider'),
    mfMaxPriceSlider: document.getElementById('mfMaxPriceSlider'),
    mfAppraisalLabel: document.getElementById('mfAppraisalLabel'),
    mfMinAppraisalInput: document.getElementById('mfMinAppraisalInput'),
    mfMaxAppraisalInput: document.getElementById('mfMaxAppraisalInput'),
    mfMinAppraisalSlider: document.getElementById('mfMinAppraisalSlider'),
    mfMaxAppraisalSlider: document.getElementById('mfMaxAppraisalSlider'),
    mfLandLabel: document.getElementById('mfLandLabel'),
    mfMinLandInput: document.getElementById('mfMinLandInput'),
    mfMaxLandInput: document.getElementById('mfMaxLandInput'),
    mfMinLandSlider: document.getElementById('mfMinLandSlider'),
    mfMaxLandSlider: document.getElementById('mfMaxLandSlider'),
    mfBldgLabel: document.getElementById('mfBldgLabel'),
    mfMinBldgInput: document.getElementById('mfMinBldgInput'),
    mfMaxBldgInput: document.getElementById('mfMaxBldgInput'),
    mfMinBldgSlider: document.getElementById('mfMinBldgSlider'),
    mfMaxBldgSlider: document.getElementById('mfMaxBldgSlider'),
    mfGradeAB: document.getElementById('mfGradeAB'),
    mfRequireRoad: document.getElementById('mfRequireRoad'),
    mfFarmlandCert: document.getElementById('mfFarmlandCert'),
    mfShareFilter: document.getElementById('mfShareFilter'),
    mfSpecialRight: document.getElementById('mfSpecialRight'),
    btnMfClear: document.getElementById('btnMfClear'),
    btnMfReset: document.getElementById('btnMfReset'),
    btnMfApply: document.getElementById('btnMfApply'),

    kpiTotal: document.getElementById('kpiTotal'),
    kpiGradeA: document.getElementById('kpiGradeA'),
    kpiGradeB: document.getElementById('kpiGradeB'),
    kpiGradeC: document.getElementById('kpiGradeC'),
    kpiGradeUnanalyzed: document.getElementById('kpiGradeUnanalyzed'),
    kpiCourt: document.getElementById('kpiCourt'),
    kpiOnbid: document.getElementById('kpiOnbid'),
    kpiBankruptcy: document.getElementById('kpiBankruptcy'),
    chkOnlyRealEstate: document.getElementById('chkOnlyRealEstate'),
    chkOnlyActive: document.getElementById('chkOnlyActive'),

    nlSearchForm: document.getElementById('nlSearchForm'),
    nlSearchInput: document.getElementById('nlSearchInput'),
    btnNlSearch: document.getElementById('btnNlSearch'),
    btnNlReset: document.getElementById('btnNlReset'),
    exampleChips: document.querySelectorAll('.example-chip[data-query]'),
    parsedChipsBar: document.getElementById('parsedChipsBar'),
    roadExpandBanner: document.getElementById('roadExpandBanner'),
    permitAdvisorMount: document.getElementById('permitAdvisorMount'),
    relaxedSearchBanner: document.getElementById('relaxedSearchBanner'),

    resultCountBadge: document.getElementById('resultCountBadge'),
    elapsedBadge: document.getElementById('elapsedBadge'),
    activeTabContext: document.getElementById('activeTabContext'),

    btnToggleAB: document.getElementById('btnToggleAB'),
    btnToggleRightsBar: document.getElementById('btnToggleRightsBar'),
    activeRightIndicator: document.getElementById('activeRightIndicator'),
    rightsDrawerBar: document.getElementById('rightsDrawerBar'),
    rightFilterGroup: document.getElementById('rightFilterGroup'),

    shareFilterSelect: document.getElementById('shareFilterSelect'),
    farmlandCertSelect: document.getElementById('farmlandCertSelect'),
    roadStatusSelect: document.getElementById('roadStatusSelect'),
    gradeSelect: document.getElementById('gradeSelect'),
    propertyTypeSelect: document.getElementById('propertyTypeSelect'),
    maxPriceSelect: document.getElementById('maxPriceSelect'),
    regionSelect: document.getElementById('regionSelect'),
    sourceSelect: document.getElementById('sourceSelect'),
    sortSelect: document.getElementById('sortSelect'),

    dropZone: document.getElementById('dropZone'),
    fileInput: document.getElementById('fileInput'),
    pdfUrlImportForm: document.getElementById('pdfUrlImportForm'),
    pdfUploadStatusBox: document.getElementById('pdfUploadStatusBox'),
    pdfUrlInput: document.getElementById('pdfUrlInput'),
    btnFetchPdfUrl: document.getElementById('btnFetchPdfUrl'),
    propertyTableBody: document.getElementById('propertyTableBody'),

    // Calendar DOM
    btnCalPrev: document.getElementById('btnCalPrev'),
    btnCalNext: document.getElementById('btnCalNext'),
    btnCalToday: document.getElementById('btnCalToday'),
    calMonthTitle: document.getElementById('calMonthTitle'),
    calDaysGrid: document.getElementById('calDaysGrid'),
    calSelectedDateTitle: document.getElementById('calSelectedDateTitle'),
    calSelectedDateSub: document.getElementById('calSelectedDateSub'),
    calModePills: document.querySelectorAll('.mode-pill[data-cal-mode]'),
    calBreakdownList: document.getElementById('calBreakdownList'),

    // Redev DOM
    redevSourceGroup: document.getElementById('redevSourceGroup'),
    btnRedevSearchToggle: document.getElementById('btnRedevSearchToggle'),
    redevZoneSearchWrap: document.getElementById('redevZoneSearchWrap'),
    redevZoneSearchInput: document.getElementById('redevZoneSearchInput'),
    redevProjectTypeSelect: document.getElementById('redevProjectTypeSelect'),
    redevStageSelect: document.getElementById('redevStageSelect'),
    redevRegionSelect: document.getElementById('redevRegionSelect'),
    redevRegionDisplayText: document.getElementById('redevRegionDisplayText'),
    redevZoneCountBadge: document.getElementById('redevZoneCountBadge'),
    redevZoneList: document.getElementById('redevZoneList'),
    redevMapCanvas: document.getElementById('redevMapCanvas'),
    redevOnlyWithItemsChk: document.getElementById('redevOnlyWithItemsChk'),
    redevShowNamesChk: document.getElementById('redevShowNamesChk'),
    redevMapEngineBadge: document.getElementById('redevMapEngineBadge'),
    redevTotalCount: document.getElementById('redevTotalCount'),
    redevSelectedZoneChip: document.getElementById('redevSelectedZoneChip'),
    redevSelectedZoneText: document.getElementById('redevSelectedZoneText'),
    btnRedevClearZone: document.getElementById('btnRedevClearZone'),
    redevPropertyTableBody: document.getElementById('redevPropertyTableBody'),

    // Topbar Actions & Settings Modal
    btnAutoWatchToggle: document.getElementById('btnAutoWatchToggle'),
    autoWatchLabel: document.getElementById('autoWatchLabel'),
    btnScanDropbox: document.getElementById('btnScanDropbox'),
    btnSyncOnbid: document.getElementById('btnSyncOnbid'),
    btnOpenSettings: document.getElementById('btnOpenSettings'),
    settingsModal: document.getElementById('settingsModal'),
    btnCloseSettings: document.getElementById('btnCloseSettings'),
    btnCancelSettings: document.getElementById('btnCancelSettings'),
    settingsForm: document.getElementById('settingsForm'),
    inputGeminiKey: document.getElementById('inputGeminiKey'),
    inputRateLimit: document.getElementById('inputRateLimit'),
    inputOnbidKey: document.getElementById('inputOnbidKey'),
    badgeGeminiStatus: document.getElementById('badgeGeminiStatus'),
    badgeOnbidStatus: document.getElementById('badgeOnbidStatus'),
    txtOpenLawUrl: document.getElementById('txtOpenLawUrl'),
    linkOpenLawMcp: document.getElementById('linkOpenLawMcp'),
    txtDropboxDir: document.getElementById('txtDropboxDir'),
    btnSaveSettings: document.getElementById('btnSaveSettings'),

    // Photo Lightbox / Unified Report Viewer DOM
    photoLightbox: document.getElementById('photoLightbox'),
    lightboxCaseBadge: document.getElementById('lightboxCaseBadge'),
    lightboxTitle: document.getElementById('lightboxTitle'),
    lightboxCounter: document.getElementById('lightboxCounter'),
    btnCloseLightbox: document.getElementById('btnCloseLightbox'),
    lightboxPhotoPanel: document.getElementById('lightboxPhotoPanel'),
    btnLightboxPrev: document.getElementById('btnLightboxPrev'),
    btnLightboxNext: document.getElementById('btnLightboxNext'),
    lightboxViewport: document.getElementById('lightboxViewport'),
    lightboxMainImg: document.getElementById('lightboxMainImg'),
    lightboxEmptyState: document.getElementById('lightboxEmptyState'),
    lightboxEmptySvg: document.getElementById('lightboxEmptySvg'),
    btnLightboxEmptyUpload: document.getElementById('btnLightboxEmptyUpload'),
    lightboxZoomBar: document.getElementById('lightboxZoomBar'),
    btnLightboxZoomOut: document.getElementById('btnLightboxZoomOut'),
    lightboxZoomPct: document.getElementById('lightboxZoomPct'),
    btnLightboxZoomIn: document.getElementById('btnLightboxZoomIn'),
    btnLightboxZoomReset: document.getElementById('btnLightboxZoomReset'),
    lightboxThumbStrip: document.getElementById('lightboxThumbStrip'),
    lightboxMapPanel: document.getElementById('lightboxMapPanel'),
    lightboxMapMeta: document.getElementById('lightboxMapMeta'),
    btnLightboxMapRecenter: document.getElementById('btnLightboxMapRecenter'),
    btnLightboxMapFullTab: document.getElementById('btnLightboxMapFullTab'),
    lightboxInlineMapCanvas: document.getElementById('lightboxInlineMapCanvas'),
    lightboxDocPanel: document.getElementById('lightboxDocPanel'),
    lightboxDocTypeBadge: document.getElementById('lightboxDocTypeBadge'),
    lightboxDocSelect: document.getElementById('lightboxDocSelect'),
    lightboxDocFilename: document.getElementById('lightboxDocFilename'),
    btnLightboxDocNewTab: document.getElementById('btnLightboxDocNewTab'),
    btnLightboxDocDownload: document.getElementById('btnLightboxDocDownload'),
    btnLightboxDocUpload: document.getElementById('btnLightboxDocUpload'),
    lightboxDocBody: document.getElementById('lightboxDocBody'),
    lightboxPdfCanvasWrap: document.getElementById('lightboxPdfCanvasWrap'),
    lightboxPdfFrame: document.getElementById('lightboxPdfFrame'),
    lightboxDocEmpty: document.getElementById('lightboxDocEmpty'),
    lightboxDocDropzone: document.getElementById('lightboxDocDropzone'),
    lightboxDocEmptyTitle: document.getElementById('lightboxDocEmptyTitle'),
    lightboxDocEmptyDesc: document.getElementById('lightboxDocEmptyDesc'),
    btnLightboxDocEmptyUpload: document.getElementById('btnLightboxDocEmptyUpload'),
    lightboxDocRawWrap: document.getElementById('lightboxDocRawWrap'),
    lightboxDocRawTitle: document.getElementById('lightboxDocRawTitle'),
    lightboxDocRawText: document.getElementById('lightboxDocRawText'),
    lightboxSidebar: document.getElementById('lightboxSidebar'),
    lightboxPhotoFileInput: document.getElementById('lightboxPhotoFileInput'),
    lightboxDocFileInput: document.getElementById('lightboxDocFileInput'),

    toastContainer: document.getElementById('toastContainer'),
  };

  /* ------------------------------------------------------------------------
     Utilities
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

  function formatKRW(won) {
    const num = Number(won);
    if (!Number.isFinite(num) || num <= 0) return '가격 미상';
    const eok = Math.floor(num / 100000000);
    const man = Math.round((num % 100000000) / 10000);
    if (eok > 0 && man > 0) {
      return `${eok.toLocaleString('ko-KR')}억 ${man.toLocaleString('ko-KR')}만원`;
    }
    if (eok > 0) {
      return `${eok.toLocaleString('ko-KR')}억원`;
    }
    if (man > 0) {
      return `${man.toLocaleString('ko-KR')}만원`;
    }
    return `${num.toLocaleString('ko-KR')}원`;
  }

  function formatKRWShort(won) {
    const num = Number(won);
    if (!Number.isFinite(num) || num <= 0) return '-';
    const eok = Math.floor(num / 100000000);
    const man = Math.round((num % 100000000) / 10000);
    if (eok > 0 && man > 0) {
      return `${eok.toLocaleString('ko-KR')}억 ${man.toLocaleString('ko-KR')}만`;
    }
    if (eok > 0) {
      return `${eok.toLocaleString('ko-KR')}억`;
    }
    if (man > 0) {
      return `${man.toLocaleString('ko-KR')}만`;
    }
    return `${num.toLocaleString('ko-KR')}원`;
  }

  function formatAreaLine(landM2, bldgM2) {
    const land = Number(landM2 || 0);
    const bldg = Number(bldgM2 || 0);
    const parts = [];
    if (land > 0) {
      const py = (land * 0.3025).toFixed(1);
      parts.push(`토지 ${land.toLocaleString('ko-KR', { maximumFractionDigits: 1 })}㎡(${py}평)`);
    }
    if (bldg > 0) {
      const py = (bldg * 0.3025).toFixed(1);
      parts.push(`건물 ${bldg.toLocaleString('ko-KR', { maximumFractionDigits: 1 })}㎡(${py}평)`);
    }
    return parts.length ? parts.join(' · ') : '면적 정보 미기재';
  }

  function formatSaleDate(dateStr) {
    if (!dateStr) return '-';
    return String(dateStr).replace(/-/g, '.');
  }

  function calcMinRate(minPrice, appraisalPrice) {
    const minVal = Number(minPrice);
    const appVal = Number(appraisalPrice);
    if (!Number.isFinite(minVal) || !Number.isFinite(appVal) || appVal <= 0) return null;
    return ((minVal / appVal) * 100).toFixed(1);
  }

  function calcPyeong(m2) {
    const num = Number(m2 || 0);
    if (!Number.isFinite(num) || num <= 0) return 0;
    return num * 0.3025;
  }

  function formatAreaCell(m2) {
    const num = Number(m2 || 0);
    if (!Number.isFinite(num) || num <= 0) return '-';
    const py = calcPyeong(num);
    return `${num.toLocaleString('ko-KR', { maximumFractionDigits: 1 })}㎡ (${py.toFixed(1)}평)`;
  }

  function formatPyeongOnly(m2) {
    const py = calcPyeong(m2);
    return py > 0 ? `${py.toFixed(1)}평` : '-';
  }

  function formatPyeongUnitPrice(priceWon, landM2, bldgM2) {
    const price = Number(priceWon || 0);
    const baseM2 = Number(bldgM2 || 0) > 0 ? Number(bldgM2) : Number(landM2 || 0);
    const py = calcPyeong(baseM2);
    if (price <= 0 || py <= 0) return '-';
    const manPerPy = Math.round(price / py / 10000);
    return `${manPerPy.toLocaleString('ko-KR')}만원/평`;
  }

  function calcDday(dateStr) {
    if (!dateStr) return '';
    const m1 = String(TODAY_STR).split('-').map(Number);
    const m2 = String(dateStr).slice(0, 10).split('-').map(Number);
    if (m2.length < 3 || m2.some((n) => !Number.isFinite(n))) return '';
    const d1 = Date.UTC(m1[0], m1[1] - 1, m1[2]);
    const d2 = Date.UTC(m2[0], m2[1] - 1, m2[2]);
    const diff = Math.round((d2 - d1) / 86400000);
    if (diff === 0) return 'D-Day';
    if (diff > 0) return `D-${diff}`;
    return `D+${Math.abs(diff)}`;
  }

  function getPinColorClass(propertyType) {
    const t = String(propertyType || '');
    if (t.includes('아파트')) {
      return 'mv2-navy';
    }
    if (t.includes('농지') || t.includes('토지') || t.includes('임야') || t === '전' || t === '답' || t.includes('과수원')) {
      return 'mv2-emerald';
    }
    if (t.includes('오피스텔') || t.includes('상가') || t.includes('근린') || t.includes('사무실') || t.includes('공장') || t.includes('창고')) {
      return 'mv2-orange';
    }
    return 'mv2-blue';
  }

  function getItemCoords(item) {
    const lat = Number(item && item.lat);
    const lng = Number(item && item.lng);
    if (Number.isFinite(lat) && Number.isFinite(lng) && lat > 32 && lat < 39.5 && lng > 124 && lng < 132) {
      return [lat, lng];
    }
    const r = String((item && item.region) || '');
    if (r.includes('부산')) return [35.1796, 129.0756];
    if (r.includes('제주')) return [33.4996, 126.5312];
    if (r.includes('인천')) return [37.4563, 126.7052];
    if (r.includes('경기')) return [37.4138, 127.5183];
    if (r.includes('충남') || r.includes('대전')) return [36.6588, 126.9728];
    if (r.includes('강원')) return [37.8228, 128.1555];
    return [37.5665, 126.9780];
  }

  async function copyToClipboard(text, label = '내용', customToast = '') {
    const val = String(text || '').trim();
    if (!val) {
      if (!customToast) showToast('복사할 내용이 없습니다.', 'warning');
      return;
    }
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(val);
      } else {
        const ta = document.createElement('textarea');
        ta.value = val;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        ta.remove();
      }
      showToast(customToast || `${label} 복사되었습니다.`, 'success');
    } catch {
      showToast('클립보드 복사에 실패했습니다.', 'error');
    }
  }

  function getPropertyPhotos(item) {
    if (!item || !item.photos) return [];
    if (Array.isArray(item.photos)) {
      return item.photos.filter((p) => typeof p === 'string' && p.trim().length > 0);
    }
    if (typeof item.photos === 'string') {
      try {
        const parsed = JSON.parse(item.photos);
        if (Array.isArray(parsed)) {
          return parsed.filter((p) => typeof p === 'string' && p.trim().length > 0);
        }
      } catch {
        return [];
      }
    }
    return [];
  }

  function getPropertyDocuments(item) {
    if (!item || !item.documents) return [];
    let docs = item.documents;
    if (typeof docs === 'string') {
      try {
        docs = JSON.parse(docs);
      } catch {
        return [];
      }
    }
    if (!Array.isArray(docs)) return [];
    return docs.filter((d) => d && typeof d === 'object' && typeof d.url === 'string' && d.url.trim().length > 0);
  }

  function getDocsByType(item, docType) {
    const docs = getPropertyDocuments(item);
    if (docType === '재산명세서' || docType === '공매재산명세서') {
      return docs.filter((d) => d.doc_type === '재산명세서' || d.doc_type === '공매재산명세서');
    }
    if (docType === '공매공고문' || docType === '공고문&첨부파일') {
      return docs.filter((d) => d.doc_type === '공매공고문' || d.doc_type === '공고문&첨부파일');
    }
    return docs.filter((d) => d.doc_type === docType);
  }

  function cleanMapSearchAddress(raw) {
    let s = String(raw || '').replace(/\s+/g, ' ').trim();
    if (!s) return '';
    if (s.startsWith('전남광주통합특별시 ')) {
      const rest = s.slice('전남광주통합특별시 '.length);
      s = (/^(동구|서구|남구|북구|광산구)\b/.test(rest) ? '광주광역시 ' : '전라남도 ') + rest;
    }
    s = s.replace(/\s*\([^)]*(?:토지|건물|압류|수탁|일반재산|이용기관|공유|지분|대지|임야|공장|창고|상가|주택|아파트|다세대|오피스텔)[^)]*\)/g, '');
    s = s.replace(/\s*(?:외|등)\s*\d+\s*(?:개\s*)?(?:필지|건|호).*$/g, '');
    const m = s.match(/^(.+?(?:동|읍|면|리|가)\s+(?:산\s*)?\d{1,4}(?:-\d{1,4})?)\b/);
    if (m) return m[1].replace(/\s+/g, ' ').trim();
    return s.replace(/\s*\([^)]*\)\s*$/, '').replace(/\s+(?:제?\d+\s*동|제?\d+\s*층|제?\d+\s*호|기타토지|대지|임야).*$/, '').replace(/\s+/g, ' ').trim();
  }

  function getExternalPortalLinks(prop) {
    const rawAddr = String((prop && (prop.address || prop.title || prop.region)) || '').trim();
    const pl = (prop && prop.portal_links && typeof prop.portal_links === 'object') ? prop.portal_links : {};
    const addr = String(pl.clean_address || cleanMapSearchAddress(rawAddr) || rawAddr).trim();
    const caseNo = String((prop && prop.case_number) || '').trim();
    const rawLat = Number(prop && prop.lat || 0);
    const rawLng = Number(prop && prop.lng || 0);
    const hasRealCoord = rawLat > 32 && rawLat < 39.5 && rawLng > 124 && rawLng < 132.5 && Number(prop && prop.coord_verified !== undefined ? prop.coord_verified : 1) !== 0;
    const [lat, lng] = hasRealCoord ? [rawLat, rawLng] : [0, 0];
    const enc = encodeURIComponent;
    const pnu = String(pl.pnu || (prop && prop.pnu) || '').trim();

    const tojieumHref = pl.tojieum || (pnu
      ? `https://www.eum.go.kr/web/ar/lu/luLandDet.jsp?pnu=${enc(pnu)}`
      : 'https://www.eum.go.kr/web/am/amMain.jsp');
    const isDirectTojieum = Boolean(pnu) || tojieumHref.includes('luLandDet.jsp?pnu=');

    const discoHref = pl.disco || (prop && prop.id
      ? `/api/properties/${prop.id}/disco-redirect`
      : 'https://www.disco.re/');
    const isDirectDisco = Boolean(pl.disco_direct || (prop && prop.id && (pnu || addr)));

    const bdsHref = pl.bdsplanet || (pnu
      ? `https://www.bdsplanet.com/map/realprice_map.ytp?pnu=${enc(pnu)}`
      : 'https://www.bdsplanet.com/map/realprice_map.ytp');
    const isDirectBds = Boolean(pnu) || bdsHref.includes('pnu=');

    const safeKakaoHref = (pl.kakao_map && !pl.kakao_map.includes(',0.0,0.0') && !pl.kakao_map.includes(',0,0'))
      ? pl.kakao_map
      : (hasRealCoord ? `https://map.kakao.com/link/map/${enc(addr)},${lat},${lng}` : `https://map.kakao.com/?q=${enc(addr)}`);
    const safeRoadviewHref = (pl.kakao_roadview && !pl.kakao_roadview.includes('/0.0,0.0') && !pl.kakao_roadview.includes('/0,0'))
      ? pl.kakao_roadview
      : (hasRealCoord ? `https://map.kakao.com/link/roadview/${lat},${lng}` : `https://map.kakao.com/?q=${enc(addr)}`);
    const safeNaverHref = `https://map.naver.com/p/search/${enc(addr)}`;

    return {
      kakaoMap: {
        label: '다음(카카오)지도',
        href: safeKakaoHref,
        isDirect: true,
        copyText: addr,
        toast: '정제된 지번 주소로 다음(카카오)지도 위치를 바로 엽니다',
      },
      kakaoRoadview: {
        label: '카카오 로드뷰',
        href: safeRoadviewHref,
        isDirect: hasRealCoord,
        copyText: addr,
        toast: '정제된 지번 주소로 카카오 로드뷰를 엽니다',
      },
      naverMap: {
        label: '네이버지도',
        href: safeNaverHref,
        isDirect: true,
        copyText: addr,
        toast: '정제된 지번 주소로 네이버지도를 바로 엽니다',
      },
      naverLand: {
        label: '네이버 부동산',
        href: pl.naver_land || `https://new.land.naver.com/search?sk=${enc(addr)}`,
        copyText: addr,
        toast: '주소가 복사되었습니다 — 네이버 부동산에서 바로 검색합니다',
      },
      hogangnono: {
        label: '호갱노노',
        href: pl.hogangnono || `https://hogangnono.com/search?q=${enc(addr)}`,
        copyText: addr,
        toast: '주소가 복사되었습니다 — 호갱노노에서 바로 검색합니다',
      },
      eum: {
        label: '토지이음',
        href: tojieumHref,
        isDirect: isDirectTojieum,
        copyText: addr,
        toast: isDirectTojieum
          ? '토지이음 해당 필지(PNU) 페이지로 바로 연결합니다!'
          : '주소가 복사되었습니다 — 토지이음 검색창에 Ctrl+V 하세요',
      },
      disco: {
        label: '디스코(DISCO)',
        href: discoHref,
        isDirect: isDirectDisco,
        copyText: addr,
        toast: isDirectDisco
          ? '디스코(DISCO) 해당 필지 페이지로 바로 연결합니다!'
          : '주소가 복사되었습니다 — 디스코 검색창에 Ctrl+V 하세요',
      },
      molit: {
        label: '국토부 실거래가',
        href: pl.molit_rt || 'https://rt.molit.go.kr/',
        copyText: addr,
        toast: '주소가 복사되었습니다 — 국토부 실거래가 검색창에 Ctrl+V 하세요',
      },
      asil: {
        label: '아실',
        href: pl.asil || 'https://asil.kr/asil/index.jsp',
        copyText: addr,
        toast: '주소가 복사되었습니다 — 아실 검색창에 Ctrl+V 하세요',
      },
      bdsplanet: {
        label: '부동산플래닛',
        href: bdsHref,
        isDirect: isDirectBds,
        copyText: addr,
        toast: isDirectBds
          ? '부동산플래닛 해당 필지(PNU) 페이지로 바로 연결합니다!'
          : '주소가 복사되었습니다 — 부동산플래닛 검색창에 Ctrl+V 하세요',
      },
      onbid: {
        label: '온비드',
        href: pl.onbid || 'https://www.onbid.co.kr/op/cta/cltrdtl/collateralRealEstateList.do',
        copyText: caseNo || addr,
        toast: caseNo
          ? '사건번호가 복사되었습니다 — 온비드 검색창에 Ctrl+V 하세요'
          : '주소가 복사되었습니다 — 온비드 검색창에 Ctrl+V 하세요',
      },
    };
  }

  function buildSmartLinkAttrs(linkObj) {
    if (!linkObj) return '';
    return `href="${escapeHtml(linkObj.href)}" target="_blank" rel="noopener noreferrer" data-autocopy="${escapeHtml(linkObj.copyText || '')}" data-autocopy-toast="${escapeHtml(linkObj.toast || '')}"`;
  }

  function getStarredMenus() {
    try {
      const raw = localStorage.getItem(FAV_MENU_STORAGE_KEY);
      const parsed = raw ? JSON.parse(raw) : [];
      return new Set(Array.isArray(parsed) ? parsed : []);
    } catch {
      return new Set();
    }
  }

  function toggleStarredMenu(menuId) {
    const set = getStarredMenus();
    if (set.has(menuId)) set.delete(menuId);
    else set.add(menuId);
    try {
      localStorage.setItem(FAV_MENU_STORAGE_KEY, JSON.stringify([...set]));
    } catch {
      // Ignore storage quota errors
    }
    return set.has(menuId);
  }

  function buildAiPrompt(prop, aiName) {
    const rate = calcMinRate(prop.min_price, prop.appraisal_price);
    const rights = Array.isArray(prop.special_rights) ? prop.special_rights.join(', ') : '없음';
    const reasons = Array.isArray(prop.signal_reasons) ? prop.signal_reasons.map((r) => `- ${r}`).join('\n') : '- 없음';
    const rawExcerpt = String(prop.raw_text || '원문 없음').slice(0, 1200);
    return [
      `[${aiName} 부동산 경공매 정밀 권리분석 요청]`,
      `아래 경매/공매 물건의 서류 요약과 권리분석 시그널을 검토하고, 1) 인수 위험 요소, 2) 서류상 허점 및 공략 가능성, 3) 적정 입찰가 전략, 4) 임장 및 법원 기록 열람 체크 포인트를 구조화해 분석해 주세요.`,
      ``,
      `- 사건번호: ${prop.case_number || '-'} (${prop.source || '대법원경매'} / ${prop.court_name || '-'})`,
      `- 소재지: ${prop.address || prop.title || '-'}`,
      `- 물건종류: ${prop.property_type || '-'} / 지분여부: ${prop.is_share ? '지분매각' : '전체지분'}`,
      `- 면적: ${formatAreaLine(prop.land_area_m2, prop.building_area_m2)}`,
      `- 감정가: ${formatKRW(prop.appraisal_price)} / 최저가: ${formatKRW(prop.min_price)} (${rate ? `${rate}%` : '-'}, 유찰 ${prop.fail_count ?? 0}회)`,
      `- 매각기일: ${formatSaleDate(prop.sale_date)} / 보증금율: ${prop.deposit_rate || 10}%`,
      `- 특수권리: ${rights || '없음'}`,
      `- 명도책임: ${prop.occupancy_note || '매수인 책임 (인도명령/명도 협의)'}`,
      `- 공략 시그널: ${prop.signal_grade || 'C'}등급 (${prop.signal_score ?? 0}점) — ${prop.signal_summary || ''}`,
      `- 서류 포착 근거:`,
      reasons,
      ``,
      `[서류 원문 발췌]`,
      rawExcerpt,
    ].join('\n');
  }

  function gradeLabel(grade) {
    if (grade === 'A') return 'A등급 · 서류상 우호 지표';
    if (grade === 'B') return 'B등급 · 현장 확인 필요';
    if (grade === '미분석' || grade === 'U') return '미분석 · 서류 확인 필요';
    return 'C등급 · 고위험 주의 지표';
  }

  function statusBadgeClass(status) {
    if (status === '신건') return 'status-new';
    if (status === '재매각') return 'status-resale';
    if (status === '준비중') return 'status-pending';
    return 'status-active';
  }

  function showToast(message, type = 'info') {
    const toast = document.createElement('div');
    toast.className = `toast ${type}`;
    toast.textContent = message;
    el.toastContainer.appendChild(toast);
    setTimeout(() => {
      toast.style.opacity = '0';
      toast.style.transition = 'opacity 0.25s ease';
      setTimeout(() => toast.remove(), 260);
    }, 3400);
  }

  async function apiFetch(url, options = {}) {
    let response = null;
    let lastErr = null;
    for (let attempt = 0; attempt < 2; attempt += 1) {
      try {
        response = await fetch(url, options);
        lastErr = null;
        break;
      } catch (err) {
        if (err && err.name === 'AbortError') {
          throw err;
        }
        lastErr = err;
        if (attempt === 0) {
          await new Promise((r) => setTimeout(r, 450));
        }
      }
    }
    if (lastErr || !response) {
      throw lastErr || new Error('서버 응답 지연 (잠시 후 다시 시도해 주세요)');
    }
    let data = null;
    try {
      data = await response.json();
    } catch {
      data = null;
    }
    if (!response.ok) {
      const msg = (data && (data.detail || data.message)) || `요청 실패 (HTTP ${response.status})`;
      throw new Error(msg);
    }
    return data;
  }

  /* ------------------------------------------------------------------------
     Custom Offline SVG Property Thumbnails (Color-Coded by property_type)
     ------------------------------------------------------------------------ */

  function renderPropertySvg(propertyType) {
    const t = String(propertyType || '');
    if (t.includes('농지') || t === '전' || t === '답' || t.includes('과수원')) {
      return `
        <svg class="thumb-svg" viewBox="0 0 76 58" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
          <rect width="76" height="58" fill="#ecfdf5"/>
          <circle cx="58" cy="14" r="6" fill="#fde047"/>
          <path d="M0 36 Q22 28 42 35 T76 32 L76 58 L0 58 Z" fill="#6ee7b7"/>
          <path d="M0 44 Q28 38 52 44 T76 42 L76 58 L0 58 Z" fill="#10b981"/>
          <path d="M12 52 L24 44 M28 54 L40 45 M46 54 L58 46" stroke="#047857" stroke-width="1.8" stroke-linecap="round"/>
          <text x="7" y="16" font-size="9" font-weight="700" fill="#047857">농지</text>
        </svg>`;
    }
    if (t.includes('토지') || t.includes('임야')) {
      return `
        <svg class="thumb-svg" viewBox="0 0 76 58" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
          <rect width="76" height="58" fill="#f0fdf4"/>
          <path d="M0 44 L22 22 L42 40 L56 26 L76 46 L76 58 L0 58 Z" fill="#86efac"/>
          <path d="M0 48 L30 34 L54 48 L76 42 L76 58 L0 58 Z" fill="#22c55e"/>
          <text x="7" y="16" font-size="9" font-weight="700" fill="#15803d">토지</text>
        </svg>`;
    }
    if (t.includes('아파트')) {
      return `
        <svg class="thumb-svg" viewBox="0 0 76 58" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
          <rect width="76" height="58" fill="#eff6ff"/>
          <rect x="14" y="15" width="22" height="39" rx="2" fill="#3b82f6"/>
          <rect x="40" y="22" width="22" height="32" rx="2" fill="#1d4ed8"/>
          <g fill="#dbeafe">
            <rect x="18" y="20" width="4" height="4"/><rect x="26" y="20" width="4" height="4"/>
            <rect x="18" y="28" width="4" height="4"/><rect x="26" y="28" width="4" height="4"/>
            <rect x="18" y="36" width="4" height="4"/><rect x="26" y="36" width="4" height="4"/>
            <rect x="44" y="27" width="4" height="4"/><rect x="52" y="27" width="4" height="4"/>
            <rect x="44" y="35" width="4" height="4"/><rect x="52" y="35" width="4" height="4"/>
          </g>
        </svg>`;
    }
    if (t.includes('상가') || t.includes('근린')) {
      return `
        <svg class="thumb-svg" viewBox="0 0 76 58" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
          <rect width="76" height="58" fill="#f5f3ff"/>
          <rect x="13" y="18" width="50" height="34" rx="2" fill="#8b5cf6"/>
          <path d="M10 24 L66 24 L62 15 L14 15 Z" fill="#6d28d9"/>
          <rect x="20" y="30" width="16" height="14" rx="1" fill="#ede9fe"/>
          <rect x="42" y="30" width="14" height="22" rx="1" fill="#ddd6fe"/>
        </svg>`;
    }
    if (t.includes('다세대') || t.includes('빌라')) {
      return `
        <svg class="thumb-svg" viewBox="0 0 76 58" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
          <rect width="76" height="58" fill="#eef2ff"/>
          <rect x="14" y="22" width="48" height="30" rx="2" fill="#6366f1"/>
          <path d="M10 24 L38 11 L66 24 Z" fill="#4338ca"/>
          <g fill="#e0e7ff">
            <rect x="20" y="28" width="7" height="6"/><rect x="34" y="28" width="7" height="6"/><rect x="48" y="28" width="7" height="6"/>
            <rect x="20" y="38" width="7" height="6"/><rect x="48" y="38" width="7" height="6"/>
          </g>
        </svg>`;
    }
    if (t.includes('단독') || t.includes('다가구') || t.includes('주택')) {
      return `
        <svg class="thumb-svg" viewBox="0 0 76 58" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
          <rect width="76" height="58" fill="#fffbeb"/>
          <path d="M14 30 L38 13 L62 30 Z" fill="#d97706"/>
          <rect x="20" y="29" width="36" height="23" rx="2" fill="#f59e0b"/>
          <rect x="33" y="37" width="10" height="15" rx="1" fill="#fef3c7"/>
        </svg>`;
    }
    if (t.includes('공장') || t.includes('창고')) {
      return `
        <svg class="thumb-svg" viewBox="0 0 76 58" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
          <rect width="76" height="58" fill="#f1f5f9"/>
          <path d="M10 52 L10 26 L28 34 L28 24 L46 34 L46 24 L66 34 L66 52 Z" fill="#64748b"/>
          <rect x="52" y="12" width="7" height="18" fill="#475569"/>
          <rect x="18" y="40" width="8" height="6" fill="#e2e8f0"/>
          <rect x="34" y="40" width="8" height="6" fill="#e2e8f0"/>
        </svg>`;
    }
    if (t.includes('오피스텔')) {
      return `
        <svg class="thumb-svg" viewBox="0 0 76 58" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
          <rect width="76" height="58" fill="#ecfeff"/>
          <rect x="22" y="11" width="32" height="43" rx="2" fill="#0891b2"/>
          <g fill="#cffafe">
            <rect x="27" y="17" width="22" height="3"/><rect x="27" y="24" width="22" height="3"/>
            <rect x="27" y="31" width="22" height="3"/><rect x="27" y="38" width="22" height="3"/>
          </g>
        </svg>`;
    }
    return `
      <svg class="thumb-svg" viewBox="0 0 76 58" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
        <rect width="76" height="58" fill="#f8fafc"/>
        <rect x="20" y="16" width="36" height="36" rx="3" fill="#2563eb"/>
        <g fill="#dbeafe">
          <rect x="26" y="22" width="6" height="6"/><rect x="44" y="22" width="6" height="6"/>
          <rect x="26" y="33" width="6" height="6"/><rect x="44" y="33" width="6" height="6"/>
        </g>
      </svg>`;
  }

  /* ------------------------------------------------------------------------
     Special Rights Meta (/api/meta/rights)
     ------------------------------------------------------------------------ */

  function getRightCategoryClass(category) {
    if (!category) return 'cat-rights';
    if (category.includes('물건') || category.includes('인허가')) return 'cat-property';
    if (category.includes('공매') || category.includes('절차')) return 'cat-public';
    return 'cat-rights';
  }

  function getRightMeta(name) {
    const found = state.rightsMap.get(name);
    if (found) return found;
    return {
      name,
      category: '권리분석',
      description: '특수권리 또는 매각 조건 확인이 필요한 물건입니다. 매각물건명세서 및 현장 임장으로 인수 여부를 점검하세요.',
    };
  }

  function applyRightsTooltips() {
    el.rightFilterGroup.querySelectorAll('button[data-right]').forEach((btn) => {
      const rightName = btn.dataset.right;
      if (!rightName) {
        btn.title = '12대 특수권리·상황 전체 보기';
        return;
      }
      const meta = getRightMeta(rightName);
      btn.title = `[${meta.category}] ${meta.name}: ${meta.description}`;
    });
  }

  async function loadRightsMeta() {
    try {
      const raw = await apiFetch('/api/meta/rights');
      const mergedMap = new Map(FALLBACK_RIGHTS_META.map((r) => [r.name, { ...r }]));

      if (raw && raw.meta && typeof raw.meta === 'object') {
        for (const [name, info] of Object.entries(raw.meta)) {
          if (!info || typeof info !== 'object') continue;
          const prev = mergedMap.get(name) || { name, category: '권리분석', description: '' };
          mergedMap.set(name, {
            name,
            category: info.group || info.category || prev.category,
            description: info.summary || info.description || prev.description,
          });
        }
      } else if (Array.isArray(raw)) {
        for (const item of raw) {
          if (!item || typeof item !== 'object') continue;
          const name = item.name || item.label;
          if (!name) continue;
          const prev = mergedMap.get(name) || { name, category: '권리분석', description: '' };
          mergedMap.set(name, {
            name,
            category: item.category || item.group || prev.category,
            description: item.description || item.summary || prev.description,
          });
        }
      }
      state.rightsMap = mergedMap;
      state.rightsMeta = [...mergedMap.values()];
    } catch {
      // Fallback already loaded
    } finally {
      applyRightsTooltips();
    }
  }

  /* ------------------------------------------------------------------------
     Stats & Favorite Count
     ------------------------------------------------------------------------ */

  function normalizeStats(raw) {
    if (!raw || typeof raw !== 'object') {
      return { total: 0, gradeA: 0, gradeB: 0, court: 0, onbid: 0, favorites: null, regions: [], bySpecialRight: {} };
    }
    const byGrade = raw.by_grade || raw.grades || {};
    const bySource = raw.by_source || raw.sources || {};
    const bySpecialRight = raw.by_special_right || raw.special_rights || {};

    const total = raw.total ?? raw.total_count ?? 0;
    const gradeA = raw.grade_a ?? raw.grade_A ?? byGrade.A ?? 0;
    const gradeB = raw.grade_b ?? raw.grade_B ?? byGrade.B ?? 0;
    const gradeC = raw.grade_c ?? raw.grade_C ?? byGrade.C ?? 0;
    const gradeUnanalyzed = byGrade['미분석'] ?? 0;
    const court = raw.court_count ?? bySource['대법원경매'] ?? 0;
    const onbid = raw.onbid_count ?? bySource['온비드공매'] ?? 0;
    const bankruptcy = (bySource['파산재산'] ?? 0) + (bySource['파산자재산'] ?? 0);
    const favorites = raw.favorites_count ?? raw.favorite_count ?? null;
    const closedTotal = Number(raw.closed_total ?? 0);

    let regions = [];
    if (Array.isArray(raw.regions)) {
      regions = raw.regions;
    } else if (raw.by_region && typeof raw.by_region === 'object') {
      regions = Object.keys(raw.by_region);
    }
    return { total, closedTotal, gradeA, gradeB, gradeC, gradeUnanalyzed, court, onbid, bankruptcy, favorites, regions, bySpecialRight };
  }

  function updateRightChipCounts(total, bySpecialRight) {
    const counts = bySpecialRight && typeof bySpecialRight === 'object' ? bySpecialRight : {};
    el.rightFilterGroup.querySelectorAll('button[data-right]').forEach((btn) => {
      const rightName = btn.dataset.right;
      const countEl = btn.querySelector('.chip-count');
      const countVal = rightName === '' ? Number(total || 0) : Number(counts[rightName] || 0);
      if (countEl) {
        countEl.textContent = countVal.toLocaleString('ko-KR');
      }
      btn.classList.toggle('has-count', countVal > 0);
      btn.classList.toggle('zero-count', rightName !== '' && countVal === 0);
    });
  }

  function mergeRegionOptions(dynamicRegions) {
    const baseRegions = ['서울', '경기', '인천', '부산', '충남', '강원', '제주'];
    const merged = [...baseRegions];
    for (const r of dynamicRegions) {
      if (r && !merged.includes(r)) merged.push(r);
    }
    const current = el.regionSelect.value;
    el.regionSelect.innerHTML = '<option value="">전체</option>' +
      merged.map((r) => `<option value="${escapeHtml(r)}">${escapeHtml(r)}</option>`).join('');
    el.regionSelect.value = merged.includes(current) ? current : '';
  }

  async function refreshFavoriteCount() {
    try {
      const favData = await apiFetch('/api/properties?only_favorites=true');
      const count = Array.isArray(favData) ? favData.length : Number(favData.count ?? (favData.items || []).length);
      el.favTabCount.textContent = count.toLocaleString('ko-KR');
    } catch {
      // Ignore if endpoint not ready
    }
  }

  async function loadStats() {
    try {
      const raw = await apiFetch('/api/stats');
      const s = normalizeStats(raw);
      el.kpiTotal.textContent = Number(s.total).toLocaleString('ko-KR');
      el.kpiGradeA.textContent = Number(s.gradeA).toLocaleString('ko-KR');
      el.kpiGradeB.textContent = Number(s.gradeB).toLocaleString('ko-KR');
      if (el.kpiGradeC) el.kpiGradeC.textContent = Number(s.gradeC).toLocaleString('ko-KR');
      if (el.kpiGradeUnanalyzed) el.kpiGradeUnanalyzed.textContent = Number(s.gradeUnanalyzed).toLocaleString('ko-KR');
      el.kpiCourt.textContent = Number(s.court).toLocaleString('ko-KR');
      el.kpiOnbid.textContent = Number(s.onbid).toLocaleString('ko-KR');
      if (el.kpiBankruptcy) el.kpiBankruptcy.textContent = Number(s.bankruptcy || 0).toLocaleString('ko-KR');
      updateRightChipCounts(s.total, s.bySpecialRight);
      if (s.regions.length > 0) {
        mergeRegionOptions(s.regions);
      }
      if (s.favorites !== null) {
        el.favTabCount.textContent = Number(s.favorites).toLocaleString('ko-KR');
      } else {
        refreshFavoriteCount();
      }
      const closedFormatted = Number(s.closedTotal || 0).toLocaleString('ko-KR');
      if (el.closedTabCount) el.closedTabCount.textContent = closedFormatted;
      if (el.closedQuickCount) el.closedQuickCount.textContent = closedFormatted;
    } catch (err) {
      console.error('Stats load error:', err);
    }
  }

  /* ------------------------------------------------------------------------
     Portal Tab Switching
     ------------------------------------------------------------------------ */

  function pushAppHistory(tab, propId = null, replace = false) {
    try {
      const safeTab = tab || 'search';
      const hash = propId ? `#tab=${encodeURIComponent(safeTab)}&prop=${encodeURIComponent(String(propId))}` : `#tab=${encodeURIComponent(safeTab)}`;
      const st = { tab: safeTab, propId: propId ? Number(propId) : null };
      if (replace) {
        window.history.replaceState(st, '', hash);
      } else if (window.location.hash !== hash) {
        window.history.pushState(st, '', hash);
      }
    } catch {
      // Ignore history API errors in restricted contexts
    }
  }

  function parseHashHistory() {
    const h = String(window.location.hash || '').replace(/^#/, '');
    if (!h) return { tab: 'search', propId: null };
    const sp = new URLSearchParams(h);
    const tab = sp.get('tab') || 'search';
    const pRaw = sp.get('prop');
    const propId = pRaw && /^\d+$/.test(pRaw) ? Number(pRaw) : null;
    return { tab, propId };
  }

  function renderFavoritesScheduleBoard(items) {
    const board = document.getElementById('favoritesScheduleBoard');
    if (!board) return;
    if (state.activeTab !== 'favorites') {
      board.classList.add('hidden');
      board.innerHTML = '';
      return;
    }
    const list = Array.isArray(items) ? items : [];
    if (!list.length) {
      board.classList.add('hidden');
      board.innerHTML = '';
      return;
    }

    const today = new Date();
    today.setHours(0, 0, 0, 0);
    const dayNames = ['일', '월', '화', '수', '목', '금', '토'];

    const scheduled = list
      .map((p) => {
        const rawDate = String(p.sale_date || '').trim();
        const m = rawDate.match(/^(\d{4})[-./]?(\d{2})[-./]?(\d{2})/);
        let dt = null;
        let diffDays = 9999;
        let dateLabel = '기일 미정';
        if (m) {
          dt = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
          dt.setHours(0, 0, 0, 0);
          diffDays = Math.round((dt.getTime() - today.getTime()) / 86400000);
          dateLabel = `${m[1]}-${m[2]}-${m[3]} (${dayNames[dt.getDay()]})`;
        }
        return { prop: p, dt, diffDays, dateLabel };
      })
      .sort((a, b) => {
        const aPast = a.diffDays < 0 ? 1 : 0;
        const bPast = b.diffDays < 0 ? 1 : 0;
        if (aPast !== bPast) return aPast - bPast;
        return a.diffDays - b.diffDays;
      });

    const upcomingCount = scheduled.filter((x) => x.dt && x.diffDays >= 0).length;
    const cardsHtml = scheduled.slice(0, 12).map(({ prop, dt, diffDays, dateLabel }) => {
      let ddayText = '미정';
      let ddayCls = 'is-normal';
      if (dt) {
        if (diffDays < 0) {
          ddayText = '기일경과';
          ddayCls = 'is-past';
        } else if (diffDays === 0) {
          ddayText = '오늘 매각';
          ddayCls = 'is-urgent';
        } else if (diffDays <= 7) {
          ddayText = `D-${diffDays}`;
          ddayCls = 'is-urgent';
        } else if (diffDays <= 14) {
          ddayText = `D-${diffDays}`;
          ddayCls = 'is-soon';
        } else {
          ddayText = `D-${diffDays}`;
          ddayCls = 'is-normal';
        }
      }
      const priceTxt = prop.min_price ? formatPrice(prop.min_price) : '-';
      return `
        <button type="button" class="fav-sched-card" data-fav-prop-id="${escapeHtml(String(prop.id || ''))}">
          <div class="fav-sched-top">
            <span class="fav-dday-pill ${ddayCls}">${escapeHtml(ddayText)}</span>
            <span class="fav-sched-date">${escapeHtml(dateLabel)}</span>
          </div>
          <div class="fav-sched-case">${escapeHtml(prop.case_number || '-')}</div>
          <div class="fav-sched-addr">${escapeHtml(prop.address || prop.title || '-')}</div>
          <div class="fav-sched-meta">최저가 <strong>${escapeHtml(priceTxt)}</strong> · ${escapeHtml(prop.property_type || '')}</div>
        </button>
      `;
    }).join('');

    board.classList.remove('hidden');
    board.innerHTML = `
      <div class="fav-sched-head">
        <div>
          <strong>📅 관심물건 경매일정 (매각임박순 · 예정 ${upcomingCount}건 / 전체 ${list.length}건)</strong>
          <span class="fav-sched-sub">카드를 클릭하면 상세 권리분석으로 바로 이동합니다</span>
        </div>
        <button type="button" id="btnFavJumpCalendar" class="btn btn-outline btn-sm">달력 전체 보기 →</button>
      </div>
      <div class="fav-sched-grid">${cardsHtml}</div>
    `;
    board.querySelectorAll('.fav-sched-card').forEach((btn) => {
      btn.addEventListener('click', () => {
        const pid = Number(btn.getAttribute('data-fav-prop-id') || 0);
        if (pid) selectProperty(pid);
      });
    });
    const jumpCal = document.getElementById('btnFavJumpCalendar');
    if (jumpCal) jumpCal.addEventListener('click', () => switchTab('calendar'));
  }

  function switchTab(tabName, options = {}) {
    if (state.detailOpen) {
      closeDetailPage({ skipRestore: true, fromHistory: true });
    }
    if (!options.fromHistory) {
      pushAppHistory(tabName, null, false);
    }

    // Abort any in-flight list request and advance monotonic sequence so older
    // responses (e.g. only_favorites=true) can never overwrite the new tab.
    if (state._loadAbortCtrl) {
      try {
        state._loadAbortCtrl.abort();
      } catch {
        // Ignore abort errors
      }
      state._loadAbortCtrl = null;
    }
    state._loadSeq = (state._loadSeq || 0) + 1;

    state.activeTab = tabName;
    if (tabName !== 'favorites') {
      const fb = document.getElementById('favoritesScheduleBoard');
      if (fb) fb.classList.add('hidden');
    }

    el.navTabs.forEach((btn) => {
      const isAct = btn.dataset.tab === tabName;
      btn.classList.toggle('active', isAct);
      btn.setAttribute('aria-selected', String(isAct));
    });

    el.searchView.classList.add('hidden');
    el.mapView.classList.add('hidden');
    el.redevSection.classList.add('hidden');
    el.calendarView.classList.add('hidden');
    const sajuEl = document.getElementById('sajuView');
    if (sajuEl) sajuEl.classList.add('hidden');
    el.detailPageView.classList.add('hidden');

    if (tabName === 'saju') {
      window.openPropertyDetailById = selectProperty;
      if (sajuEl) sajuEl.classList.remove('hidden');
      if (window.SajuLandUI) window.SajuLandUI.init();
      return;
    }

    if (tabName === 'redev') {
      el.redevSection.classList.remove('hidden');
      initRedevMapEngine();
      loadRedevZones();
      setTimeout(() => {
        if (window.RedevMapV2) window.RedevMapV2.invalidateSize();
      }, 60);
      return;
    }

    if (tabName === 'calendar') {
      el.calendarView.classList.remove('hidden');
      loadCalendar();
      return;
    }

    if (tabName === 'map') {
      el.mapView.classList.remove('hidden');
      el.mapSearchInput.value = state.nlQuery;
      syncMapQuickFilterPills();
      initMapEngine();
      if (!options.skipLoad) {
        loadProperties().then(() => {
          if (options.focusPropId) {
            focusPropertyOnMap(options.focusPropId);
          } else {
            fitMapToProperties();
          }
        });
      } else {
        renderMapPins();
        if (options.focusPropId) {
          focusPropertyOnMap(options.focusPropId);
        }
      }
      setTimeout(() => {
        if (state.leafletMap) state.leafletMap.invalidateSize();
      }, 60);
      return;
    }

    el.searchView.classList.remove('hidden');

    const isClosedTab = tabName === 'closed';
    if (el.closedArchiveBanner) {
      el.closedArchiveBanner.classList.toggle('hidden', !isClosedTab);
      el.closedArchiveBanner.style.display = isClosedTab ? 'flex' : 'none';
    }
    if (el.chkOnlyActiveWrap) {
      el.chkOnlyActiveWrap.classList.toggle('hidden', isClosedTab);
    }
    if (el.btnJumpClosedTab) {
      el.btnJumpClosedTab.classList.toggle('hidden', isClosedTab);
    }
    if (!isClosedTab && (tabName === 'search' || tabName === 'new')) {
      state.onlyActive = true;
      if (el.chkOnlyActive) el.chkOnlyActive.checked = true;
    }

    if (tabName === 'closed') {
      el.activeTabContext.textContent = '낙찰·종결된 물건 보관함 (진행중 검색에서 자동 제외)';
      el.activeTabContext.classList.remove('hidden');
    } else if (tabName === 'new') {
      el.activeTabContext.textContent = '경매신건 자동 필터 (신건)';
      el.activeTabContext.classList.remove('hidden');
    } else if (tabName === 'favorites') {
      el.activeTabContext.textContent = '관심물건 모아보기';
      el.activeTabContext.classList.remove('hidden');
    } else {
      el.activeTabContext.textContent = '';
      el.activeTabContext.classList.add('hidden');
    }

    if (!options.skipLoad) {
      loadProperties();
    }
  }

  /* ------------------------------------------------------------------------
     Parsed Chips & Active Calendar Chips Bar
     ------------------------------------------------------------------------ */

  function renderParsedChipsBar() {
    const chips = [];

    // Active calendar drill-down chips (removable)
    if (state.saleDate) {
      chips.push({
        label: `매각일: ${formatSaleDate(state.saleDate)}`,
        type: 'calendar',
        removable: 'saleDate',
      });
    }
    if (state.courtName) {
      chips.push({
        label: `법원: ${state.courtName}`,
        type: 'calendar',
        removable: 'courtName',
      });
    }

    // Parsed natural-language query chips
    const parsedChips = state.parsedQuery && Array.isArray(state.parsedQuery.parsed_chips)
      ? state.parsedQuery.parsed_chips
      : [];
    for (const c of parsedChips) {
      if (c && c.label) {
        chips.push({
          label: c.label,
          type: c.type || 'attr',
          removable: null,
        });
      }
    }

    // Transparent yellow warning chip for unrecognized tokens (never silently 0-count!)
    const unrec = state.parsedQuery && Array.isArray(state.parsedQuery.unrecognized_tokens)
      ? state.parsedQuery.unrecognized_tokens.filter(Boolean)
      : [];
    if (unrec.length) {
      chips.push({
        label: `인식하지 못한 조건: ${unrec.join(', ')}`,
        type: 'warn-unrecognized',
        removable: null,
      });
    }

    if (!chips.length) {
      el.parsedChipsBar.classList.add('hidden');
      el.parsedChipsBar.innerHTML = '';
      return;
    }

    el.parsedChipsBar.classList.remove('hidden');
    const pq = state.parsedQuery;
    let modeLabel = '적용 조건';
    if (pq && pq.raw_query) {
      if (pq.parser_mode === 'ai') {
        const prov = pq.ai_provider ? ` (${pq.ai_provider})` : '';
        modeLabel = `🤖 AI 검색 해석${prov}`;
      } else if (pq.parser_mode === 'direct_case') {
        modeLabel = '🔎 사건번호 직접 조회';
      } else {
        modeLabel = '⚡ FTS5·규칙 고속 검색';
      }
    }
    const geo = state.lastVworldGeo;
    const geoBanner = (geo && geo.title)
      ? `<span class="parsed-chip type-region" style="background:#ecfeff;border-color:#67e8f9;color:#0e7490;font-weight:700;">📍 VWorld 위치 실조회: ${escapeHtml(geo.mode === 'zero_exact_nearby' ? `'${geo.query}' 직접일치 0건 → ${geo.address || geo.title} 반경 ${geo.radius_km}km 인근 ${geo.nearby_count}건` : `${geo.title} (${geo.address || '좌표 확인'}) 반경 ${geo.radius_km}km · ${geo.nearby_count}건`)}</span>`
      : '';
    el.parsedChipsBar.innerHTML = `
      <span class="parsed-bar-label">${escapeHtml(modeLabel)}</span>
      ${chips.map((c) => `
        <span class="parsed-chip type-${escapeHtml(c.type)}">
          <span>${escapeHtml(c.label)}</span>
          ${c.removable ? `<button type="button" class="parsed-chip-remove" data-remove="${escapeHtml(c.removable)}" aria-label="조건 해제">&times;</button>` : ''}
        </span>
      `).join('')}
      ${geoBanner}
    `;
  }

  /* ------------------------------------------------------------------------
     Property Search & Table Rendering
     ------------------------------------------------------------------------ */

  async function loadProperties(options = {}) {
    const seq = ++state._loadSeq;
    if (state._loadAbortCtrl) {
      try {
        state._loadAbortCtrl.abort();
      } catch {
        // Ignore abort errors
      }
    }
    const abortCtrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
    state._loadAbortCtrl = abortCtrl;
    const reqTab = state.activeTab;

    // Immediately clear stale empty/favorites UI while the new tab's request is in flight
    if (el.propertyTableBody && (state.properties.length === 0 || reqTab !== 'favorites')) {
      el.propertyTableBody.innerHTML =
        '<tr><td colspan="4" class="table-empty">물건 목록을 불러오는 중입니다...</td></tr>';
    }
    if (el.resultCountBadge && state.properties.length === 0) {
      el.resultCountBadge.textContent = '...';
    }

    const useServerPaging = (reqTab !== 'map');
    const pageSize = state.pageSize || 20;
    const reqPage = options.keepPage ? (state.currentPage || 1) : 1;
    if (!options.keepPage) {
      state.currentPage = 1;
    }

    const params = new URLSearchParams();
    if (useServerPaging) {
      params.set('page', String(reqPage));
      params.set('page_size', String(pageSize));
    }

    const nlTrim = state.nlQuery.trim();
    if (nlTrim) {
      params.set('nl_query', nlTrim);
    }

    // Only send explicit grade filter when user chose one (default '' = all A/B/C)
    if (state.grades) {
      params.set('grades', state.grades);
    }
    if (state.shareFilter && state.shareFilter !== 'all') {
      params.set('share_filter', state.shareFilter);
    }
    if (state.farmlandCert === 'true' || state.farmlandCert === 'false') {
      params.set('farmland_cert_required', state.farmlandCert);
    }
    if (state.propertyType) {
      params.set('property_type', state.propertyType);
    }
    if (state.usageGroup) {
      params.set('usage_group', state.usageGroup);
    }
    if (state.minPrice) {
      params.set('min_price', state.minPrice);
    }
    if (state.maxPrice) {
      params.set('max_price', state.maxPrice);
    }
    if (state.minAppraisal) {
      params.set('min_appraisal', state.minAppraisal);
    }
    if (state.maxAppraisal) {
      params.set('max_appraisal', state.maxAppraisal);
    }
    if (state.minLandPy) {
      params.set('min_land_m2', (Number(state.minLandPy) * PYEONG_TO_M2).toFixed(2));
    }
    if (state.maxLandPy) {
      params.set('max_land_m2', (Number(state.maxLandPy) * PYEONG_TO_M2).toFixed(2));
    }
    if (state.minBldgPy) {
      params.set('min_building_m2', (Number(state.minBldgPy) * PYEONG_TO_M2).toFixed(2));
    }
    if (state.maxBldgPy) {
      params.set('max_building_m2', (Number(state.maxBldgPy) * PYEONG_TO_M2).toFixed(2));
    }
    if (state.failFilter === '5+') {
      params.set('min_fail_count', '5');
    } else if (state.failFilter !== '') {
      params.set('exact_fail_count', state.failFilter);
    }
    if (state.roadStatus) {
      params.set('road_status', state.roadStatus);
    } else if (state.requireRoadAccess) {
      params.set('require_road_access', 'true');
    }
    if (state.region) {
      params.set('region', state.region);
    }
    if (state.sigungu) {
      params.set('sigungu', state.sigungu);
    }
    if (state.emd) {
      params.set('emd', state.emd);
    }
    if (state.source) {
      params.set('source', state.source);
    }
    if (Array.isArray(state.excludeRights) && state.excludeRights.length) {
      params.set('exclude_rights', state.excludeRights.join(','));
    }
    if (Array.isArray(state.includeZones) && state.includeZones.length) {
      params.set('include_zones', state.includeZones.join(','));
    }
    if (Array.isArray(state.excludeZones) && state.excludeZones.length) {
      params.set('exclude_zones', state.excludeZones.join(','));
    }
    if (state.topoHeight) {
      params.set('topo_height', state.topoHeight);
    }
    if (state.topoShape) {
      params.set('topo_shape', state.topoShape);
    }
    if (state.maxSlopeDeg) {
      params.set('max_slope_deg', String(state.maxSlopeDeg));
    }
    params.set('only_real_estate', state.onlyRealEstate ? 'true' : 'false');
    if (reqTab === 'closed' || state.statusMode === '낙찰' || state.statusMode === '취하/취소') {
      if (state.statusMode === '낙찰' || state.statusMode === '취하/취소') {
        params.set('only_closed', 'false');
        params.set('only_active', 'false');
        params.set('status', state.statusMode);
      } else {
        params.set('only_closed', 'true');
        params.set('only_active', 'false');
      }
    } else if (state.statusMode === '전체') {
      params.set('only_closed', 'false');
      params.set('only_active', 'false');
    } else if (state.statusMode === '신건') {
      params.set('only_closed', 'false');
      params.set('only_active', 'true');
      params.set('status', '신건');
    } else {
      params.set('only_closed', 'false');
      params.set('only_active', state.onlyActive ? 'true' : 'false');
    }
    if (state.safetyModeOverride) {
      params.set('safety_mode', state.safetyModeOverride);
    }
    if (state.specialRight) {
      params.set('special_right', state.specialRight);
    }
    if (state.saleDate) {
      params.set('sale_date', state.saleDate);
    }
    if (state.courtName) {
      params.set('court_name', state.courtName);
    }
    if (reqTab === 'new') {
      params.set('status', '신건');
    } else if (reqTab === 'map' && state.mapStatusFilter) {
      params.set('status', state.mapStatusFilter);
    }
    if (reqTab === 'favorites' && state.activeTab === 'favorites') {
      params.set('only_favorites', 'true');
    }
    if (state.sortBy) {
      params.set('sort_by', state.sortBy);
    }

    const t0 = performance.now();
    try {
      const fetchOpts = abortCtrl ? { signal: abortCtrl.signal } : {};
      const data = await apiFetch(`/api/properties?${params.toString()}`, fetchOpts);
      if (seq !== state._loadSeq) {
        return;
      }
      if (reqTab === 'favorites' && state.activeTab !== 'favorites') {
        return;
      }
      if (reqTab !== state.activeTab && (reqTab === 'search' || state.activeTab === 'search')) {
        return;
      }
      const items = Array.isArray(data) ? data : (data.items || []);
      const totalCnt = Number((data && (data.total_count ?? data.count)) ?? items.length);
      const totalPgs = Number((data && data.total_pages) || Math.max(1, Math.ceil(totalCnt / (state.pageSize || 40))));
      const curPg = Number((data && data.page) || state.currentPage || 1);
      const serverElapsed = data && typeof data.elapsed_ms === 'number'
        ? data.elapsed_ms
        : (performance.now() - t0);

      state.properties = items;
      state.totalCount = totalCnt;
      state.totalPages = totalPgs;
      state.currentPage = curPg;
      state.parsedQuery = data && data.parsed_query ? data.parsed_query : null;
      state.lastVworldGeo = data && data.vworld_geo ? data.vworld_geo : null;
      state.lastFunnel = data && data.funnel ? data.funnel : null;
      state.lastEffectiveFilters = data && data.effective_filters ? data.effective_filters : null;
      state.lastRelaxed = Boolean(data && data.relaxed);
      state.lastRelaxedNote = String((data && (data.relaxed_note || data.relaxed_reason)) || '').trim();
      state.permitBlueprint = (data && data.permit_blueprint)
        || (data && data.parsed_query && data.parsed_query.permit_blueprint)
        || null;
      state.lawAliasesResolved = (data && data.law_aliases_resolved)
        || (data && data.parsed_query && data.parsed_query.law_aliases_resolved)
        || (state.permitBlueprint && state.permitBlueprint.law_aliases_resolved)
        || [];
      state.permitStats = (data && (data.permit_stats || data.permit_summary || data.permit_filter_summary || data.permit_eval_summary))
        || (state.permitBlueprint && (state.permitBlueprint.filter_summary || state.permitBlueprint.stats || state.permitBlueprint.counts))
        || null;

      syncDropdownsWithEffectiveFilters(state.lastEffectiveFilters);
      syncMisgoSidebarControls();

      el.resultCountBadge.textContent = totalCnt.toLocaleString('ko-KR');
      el.elapsedBadge.textContent = `${serverElapsed.toFixed(0)}ms`;

      renderParsedChipsBar();
      renderRoadExpandBanner();
      renderPermitAdvisorCard(data);
      renderRelaxedSearchBanner();
      renderPropertyTable();
      if (state.activeTab === 'map') {
        renderMapPins();
      }
    } catch (err) {
      if ((err && err.name === 'AbortError') || seq !== state._loadSeq) {
        return;
      }
      const pgBarErr = document.getElementById('tablePaginationBar');
      if (pgBarErr) {
        pgBarErr.classList.add('hidden');
        pgBarErr.style.display = 'none';
      }
      el.propertyTableBody.innerHTML = `
        <tr><td colspan="4" class="table-empty">
          <div style="margin-bottom:8px;">목록 조회 오류: ${escapeHtml(err.message)}</div>
          <button type="button" id="btnRetryListFetch" class="btn btn-primary btn-sm">🔄 다시 조회</button>
        </td></tr>
      `;
      document.getElementById('btnRetryListFetch')?.addEventListener('click', () => loadProperties());
      showToast(err.message, 'error');
    }
  }

  function getConcretePropertyType(item) {
    if (!item || typeof item !== 'object') {
      return { label: '부동산', jimok: '', combined: '부동산' };
    }
    const dt = String(item.detailed_type || item.building_subtype || item.display_type_hint || '').trim();
    const pt = String(item.property_type || '').trim();
    const jm = String(item.jimok || '').trim();
    let base = dt || pt || '부동산';
    if ((!base || base === '기타' || base === '부동산') && dt && dt !== '기타') {
      base = dt;
    }
    if ((!base || base === '기타' || base === '부동산') && jm) {
      base = jm;
    }
    if (base === '기타' && pt && pt !== '기타') {
      base = pt;
    }
    if (jm && !base.includes(jm)) {
      return { label: base, jimok: jm, combined: `${base} · 지목:${jm}` };
    }
    return { label: base || '부동산', jimok: jm, combined: base || '부동산' };
  }

  function renderCleanTypeCard(propertyType) {
    const t = String(propertyType || '부동산');
    if (t.includes('임야')) return '<div class="type-thumb-card ttc-forest"><span class="ttc-label">임야</span><span class="ttc-sub">토지</span></div>';
    if (t.includes('농지') || t === '전' || t === '답' || t.includes('과수원')) return '<div class="type-thumb-card ttc-farm"><span class="ttc-label">농지</span><span class="ttc-sub">전·답</span></div>';
    if (t.includes('토지') || t.includes('대지') || t.includes('잡종지')) return '<div class="type-thumb-card ttc-land"><span class="ttc-label">토지</span><span class="ttc-sub">대지·잡</span></div>';
    if (t.includes('아파트') || t.includes('주상복합')) return '<div class="type-thumb-card ttc-apt"><span class="ttc-label">아파트</span><span class="ttc-sub">주거</span></div>';
    if (t.includes('다세대') || t.includes('빌라') || t.includes('연립')) return '<div class="type-thumb-card ttc-villa"><span class="ttc-label">빌라</span><span class="ttc-sub">다세대</span></div>';
    if (t.includes('단독') || t.includes('다가구') || t.includes('주택')) return '<div class="type-thumb-card ttc-house"><span class="ttc-label">단독</span><span class="ttc-sub">주택</span></div>';
    if (t.includes('오피스텔')) return '<div class="type-thumb-card ttc-apt"><span class="ttc-label">오피스텔</span><span class="ttc-sub">업무·주거</span></div>';
    if (t.includes('상가') || t.includes('근린') || t.includes('점포') || t.includes('숙박')) return '<div class="type-thumb-card ttc-shop"><span class="ttc-label">상가</span><span class="ttc-sub">근린</span></div>';
    if (t.includes('공장') || t.includes('창고') || t.includes('지식산업')) return '<div class="type-thumb-card ttc-factory"><span class="ttc-label">공장</span><span class="ttc-sub">창고</span></div>';
    return `<div class="type-thumb-card ttc-etc"><span class="ttc-label">${escapeHtml(t.slice(0, 5))}</span><span class="ttc-sub">부동산</span></div>`;
  }

  function renderPropertyRowHtml(item) {
    const grade = item.signal_grade || '미분석';
    const score = Number(item.signal_score ?? 0);
    const isSelected = item.id === state.selectedId;
    const isFav = Boolean(item.is_favorite);
    const rate = calcMinRate(item.min_price, item.appraisal_price);
    const rights = Array.isArray(item.special_rights) ? item.special_rights : [];
    const attrTags = Array.isArray(item.attribute_tags) ? item.attribute_tags : [];
    const isOnbid = (item.source || '').includes('온비드');
    const isBankruptcy = (item.source || '').includes('파산') || String(item.case_number || '').includes('파산');
    const isShareItem = Boolean(item.is_share) || rights.some((r) => String(r).includes('지분'));
    const shareRightTag = rights.find((r) => String(r).includes('지분')) || '공유지분';
    const isCoOwnedWarn = !isShareItem && String(item.share_evidence || '').includes('공유 필지');
    const typeInfo = getConcretePropertyType(item);
    const failCount = Number(item.fail_count ?? 0);
    const status = item.status || (failCount === 0 ? '신건' : '진행중');
    const areaLine = formatAreaLine(item.land_area_m2, item.building_area_m2);
    const photos = getPropertyPhotos(item);
    const hasPhotos = photos.length > 0;
    const hasRedev = Boolean(item.redev_zone_name);
    const redevLabel = `재개발·${item.redev_project_type || '정비구역'}`;
    const dday = calcDday(item.sale_date);
    const isUrgentDday = dday === 'D-Day' || (dday.startsWith('D-') && Number(dday.slice(2)) <= 5);
    const pLinks = getExternalPortalLinks(item);

    const addrText = String(item.address || item.title || '주소 미기재').trim();
    const titleText = String(item.title || '').trim();
    const normA = addrText.replace(/\s+/g, '');
    const normT = titleText.replace(/\([^)]*\)/g, '').replace(/\s+/g, '');
    const showSubTitle = Boolean(titleText && normT && normT !== normA && !normT.startsWith(normA));

    const extraPills = [];
    if (item.farmland_cert_required === 0 && !attrTags.includes('농취증불요')) {
      extraPills.push({ text: '농취증불요', cls: 'tag-good' });
    } else if (item.farmland_cert_required === 1 && !attrTags.includes('농취증필요')) {
      extraPills.push({ text: '농취증필요', cls: 'tag-warn' });
    }
    const roadStatus = item.road_status || '정보 미기재';
    const roadRaw = item.road_side_raw || '';
    const roadPill = window.RoadUI
      ? window.RoadUI.renderRoadPill(item)
      : (roadStatus === '접도(차량가능)' || roadStatus === '접도 확인'
          ? { text: roadRaw ? `접도(${roadRaw})` : '차량접도', cls: 'tag-good' }
          : roadStatus === '세로(차량불가)'
            ? { text: '⚠ 세로(차량불가)', cls: 'tag-road-narrow' }
            : roadStatus === '맹지'
              ? { text: '맹지', cls: 'tag-warn' }
              : null);
    if (roadPill) extraPills.push(roadPill);

    const cleanSummary = String(item.signal_summary || '')
      .replace(/^\[[ABC미분석]+등급[^\]]*\]\s*/i, '')
      .trim();

    return `
      <tr class="${isSelected ? 'selected' : ''}" data-id="${item.id}" tabindex="0">
        <td class="col-photo">
          <div class="prop-thumb-wrap ${hasPhotos ? 'has-photo' : ''}" ${hasPhotos ? `data-lightbox-id="${item.id}" title="사진 크게 보기 (${photos.length}장)"` : ''}>
            <img
              class="prop-thumb-img"
              src="/api/properties/${item.id}/thumb-image"
              alt="${escapeHtml(addrText)}"
              loading="lazy"
              onload="this.classList.add('is-loaded')"
              onerror="this.classList.add('hidden'); if(this.nextElementSibling) this.nextElementSibling.classList.remove('hidden');"
            />
            <div class="prop-thumb-fallback hidden">${renderCleanTypeCard(typeInfo.label)}</div>
            ${hasPhotos ? `<span class="thumb-photo-count">${photos.length}</span>` : ''}
            <button
              type="button"
              class="heart-btn ${isFav ? 'active' : ''}"
              data-fav-id="${item.id}"
              aria-label="${isFav ? '관심물건 해제' : '관심물건 등록'}"
              title="${isFav ? '관심물건 해제' : '관심물건 등록'}"
            >
              <svg viewBox="0 0 24 24" width="13" height="13" fill="${isFav ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
                <path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"></path>
              </svg>
            </button>
          </div>
        </td>

        <td class="col-info">
          <div class="row-case-line">
            <span class="source-badge ${isOnbid ? 'onbid' : (isBankruptcy ? 'bankruptcy' : '')}">${escapeHtml(item.source || '대법원경매')}</span>
            <span class="row-type-pill">${escapeHtml(typeInfo.combined)}</span>
            ${item.prpos_area ? `<span class="attr-tag" style="background:#eff6ff;color:#1d4ed8;border:1px solid #bfdbfe;font-weight:700;">${escapeHtml(item.prpos_area)}</span>` : ''}
            ${item.topo_height ? (() => {
              const isSt = item.topo_height === '급경사' || item.topo_height === '고지';
              const sTxt = (item.slope_deg !== null && item.slope_deg !== undefined && item.slope_deg !== '') ? ` ${Number(item.slope_deg).toFixed(1)}°` : '';
              return `<span class="attr-tag" style="background:${isSt ? '#fef2f2' : '#f0fdf4'};color:${isSt ? '#b91c1c' : '#166534'};border:1px solid ${isSt ? '#fca5a5' : '#86efac'};font-weight:700;" title="국토부 공적 지형고저${item.topo_shape ? ' · 형상: ' + item.topo_shape : ''}${item.elevation_m ? ' · 해발 ' + item.elevation_m + 'm' : ''}">⛰️ ${escapeHtml(item.topo_height)}${escapeHtml(sTxt)}</span>`;
            })() : ''}
            ${isShareItem ? `<span class="prop-share-badge" style="background:#fee2e2;color:#b91c1c;border:1px solid #f87171;font-weight:800;" title="${escapeHtml(item.share_evidence || '공유지분 매각 — 단독소유 불가')}">🔴 ${escapeHtml(shareRightTag)}</span>` : (isCoOwnedWarn ? `<span class="prop-share-badge" style="background:#fef3c7;color:#92400e;border:1px solid #fcd34d;font-weight:700;" title="${escapeHtml(item.share_evidence)}">⚠️ 공유필지 확인</span>` : '')}
            <span class="row-case-no">${escapeHtml(item.case_number || '-')}</span>
            <span class="row-court-name">${escapeHtml(item.court_name || '')}</span>
            ${hasRedev ? `<span class="redev-badge">${escapeHtml(redevLabel)}</span>` : ''}
          </div>
          <div class="row-address-main">
            ${escapeHtml(addrText)}${typeof item.distance_km === 'number' ? ` <span style="display:inline-block;margin-left:5px;padding:1px 6px;border-radius:999px;background:#ecfeff;border:1px solid #67e8f9;color:#0e7490;font-size:11px;font-weight:700;">📍 ${item.distance_km.toFixed(1)}km</span>` : ''}
          </div>
          ${showSubTitle ? `<div class="info-title-sub">${escapeHtml(titleText)}</div>` : ''}
          ${renderPermitRowVerdict(item)}
          ${item.match_evidence ? `<div style="margin:2px 0 4px;"><span style="display:inline-block;padding:1px 7px;border-radius:999px;background:#eff6ff;border:1px solid #bfdbfe;color:#1d4ed8;font-size:11px;font-weight:700;">🔍 일치근거: ${escapeHtml(item.match_evidence)}</span></div>` : ''}
          <div class="row-spec-line">
            <span>${escapeHtml(areaLine)}</span>
            <span class="row-quick-portals" onclick="event.stopPropagation()">
              <a class="row-portal-chip rp-disco" ${buildSmartLinkAttrs(pLinks.disco)} onclick="event.stopPropagation()">디스코 ↗</a>
              <button type="button" class="row-portal-chip rp-eum" onclick="event.stopPropagation(); window.openLandUseModal(${item.id});">토지이음</button>
            </span>
          </div>
          <div class="info-tags">
            ${extraPills.slice(0, 2).map((p) => `<span class="attr-tag ${p.cls}">${escapeHtml(p.text)}</span>`).join('')}
            ${rights.slice(0, 3).map((r) => {
              const meta = getRightMeta(r);
              const catCls = getRightCategoryClass(meta.category);
              return `<span class="right-tag ${catCls}" title="${escapeHtml(`[${meta.category}] ${meta.description}`)}">${escapeHtml(r)}</span>`;
            }).join('')}
            ${rights.length > 3 ? `<span class="attr-tag tag-muted">+${rights.length - 3}</span>` : ''}
          </div>
        </td>

        <td class="col-price">
          <div class="row-price-app">감 ${escapeHtml(formatKRWShort(item.appraisal_price))}</div>
          ${Number(item.winning_bid_price || 0) > 0
            ? `<div class="row-price-min" style="color:#b91c1c;">낙찰 ${escapeHtml(formatKRWShort(item.winning_bid_price))}</div>
               <div class="price-ratio-row">
                 ${Number(item.winning_bid_rate || 0) > 0 ? `<span class="ratio-pill" style="background:#fee2e2;color:#991b1b;border-color:#fca5a5;">${Number(item.winning_bid_rate).toFixed(1)}%</span>` : ''}
                 ${Number(item.bidder_count || 0) > 0 ? `<span style="font-size:11px;color:#475569;margin-left:4px;">응찰 ${Number(item.bidder_count)}명</span>` : ''}
               </div>`
            : `<div class="row-price-min">${escapeHtml(formatKRWShort(item.min_price))}</div>
               <div class="price-ratio-row">
                 ${rate ? `<span class="ratio-pill">${rate}%</span>` : ''}
                 <span style="font-size:11px;color:#64748b;margin-left:4px;">${failCount > 0 ? `유찰 ${failCount}회` : '신건'}</span>
               </div>`}
        </td>

        <td class="col-date">
          <div style="display:flex;align-items:center;gap:4px;flex-wrap:wrap;margin-bottom:3px;">
            <span class="status-badge ${statusBadgeClass(status)}">${escapeHtml(status)}</span>
            ${item.closed_date
              ? `<span style="font-size:12px;font-weight:700;color:#991b1b;">개찰 ${escapeHtml(formatSaleDate(item.closed_date))}</span>`
              : `<span style="font-size:12.5px;font-weight:700;color:#1e293b;">${escapeHtml(formatSaleDate(item.sale_date))}</span>${dday ? `<span class="row-dday-pill ${isUrgentDday ? 'urgent' : ''}">${escapeHtml(dday)}</span>` : ''}`}
          </div>
          <span class="grade-badge grade-${escapeHtml(grade === '미분석' ? 'U' : grade)}">${grade === '미분석' ? '미분석' : `${escapeHtml(grade)}등급 · ${score}점`}</span>
          ${cleanSummary ? `<div class="row-signal-1line" title="${escapeHtml(item.signal_summary || '')}">${escapeHtml(cleanSummary)}</div>` : ''}
        </td>
      </tr>
    `;
  }

  function syncDropdownsWithEffectiveFilters(eff) {
    if (!eff) return;
    if (el.shareFilterSelect && eff.share_filter) {
      el.shareFilterSelect.value = eff.share_filter;
    }
    if (el.farmlandCertSelect) {
      el.farmlandCertSelect.value = eff.farmland_cert_required || '';
    }
    if (el.roadStatusSelect) {
      const rsVal = (eff.road_status === '접도 확인' && ![...el.roadStatusSelect.options].some((o) => o.value === '접도 확인'))
        ? '접도(차량가능)'
        : (eff.road_status || '');
      el.roadStatusSelect.value = rsVal;
    }
    if (el.gradeSelect) {
      const gv = eff.grades || '';
      if ([...el.gradeSelect.options].some((o) => o.value === gv)) {
        el.gradeSelect.value = gv;
      }
    }
    if (el.propertyTypeSelect) {
      const pt = eff.property_type || '';
      if ([...el.propertyTypeSelect.options].some((o) => o.value === pt)) {
        el.propertyTypeSelect.value = pt;
      }
    }
    if (el.maxPriceSelect) {
      const mp = eff.max_price ? String(eff.max_price) : '';
      if (mp && ![...el.maxPriceSelect.options].some((o) => o.value === mp)) {
        const opt = document.createElement('option');
        opt.value = mp;
        opt.textContent = `${formatKRWShort(Number(mp))} 이하`;
        opt.dataset.dynamic = 'true';
        el.maxPriceSelect.appendChild(opt);
      }
      el.maxPriceSelect.value = mp;
    }
    if (el.regionSelect) {
      const rg = eff.region || '';
      if ([...el.regionSelect.options].some((o) => o.value === rg)) {
        el.regionSelect.value = rg;
      }
    }
    if (el.sourceSelect) {
      const sc = eff.source || '';
      if ([...el.sourceSelect.options].some((o) => o.value === sc)) {
        el.sourceSelect.value = sc;
      }
    }
    if (window.PrecisionFilterUI && typeof window.PrecisionFilterUI.syncFromExternal === 'function') {
      window.PrecisionFilterUI.syncFromExternal({
        shareFilter: eff.share_filter || state.shareFilter || 'all',
        roadStatus: eff.road_status !== undefined ? eff.road_status : state.roadStatus,
        source: eff.source !== undefined ? eff.source : state.source,
        grades: eff.grades !== undefined ? eff.grades : state.grades,
      });
    }
  }

  function buildLawSearchUrl(lawName) {
    const q = String(lawName || '').trim();
    return q ? `https://www.law.go.kr/lsSc.do?menuId=1&subMenuId=15&tabMenuId=81&query=${encodeURIComponent(q)}` : 'https://www.law.go.kr/';
  }

  function buildOrdinanceSearchUrl(queryText) {
    const q = String(queryText || '').trim();
    return q ? `https://www.law.go.kr/ordinSc.do?menuId=3&subMenuId=27&tabMenuId=139&query=${encodeURIComponent(q)}` : 'https://www.law.go.kr/ordinSc.do?menuId=3&subMenuId=27&tabMenuId=139';
  }

  function toStringArray(val, mode = 'tags') {
    if (!val) return [];
    if (Array.isArray(val)) {
      return val
        .map((x) => {
          if (typeof x === 'string') return x.trim();
          if (x && typeof x === 'object') return String(x.label || x.name || x.title || x.text || x.desc || '').trim();
          return '';
        })
        .filter(Boolean);
    }
    if (typeof val === 'string') {
      const trimmed = val.trim();
      if (!trimmed) return [];
      if (mode === 'lines') {
        return trimmed.split(/\r?\n+/).map((s) => s.trim()).filter(Boolean);
      }
      return trimmed.split(/[,\n·]+/).map((s) => s.trim()).filter(Boolean);
    }
    return [];
  }

  function mergeStringArrays(sources, mode = 'lines') {
    const out = [];
    const seen = new Set();
    sources.forEach((src) => {
      toStringArray(src, mode).forEach((s) => {
        if (!seen.has(s)) {
          seen.add(s);
          out.push(s);
        }
      });
    });
    return out;
  }

  function normalizeLawAliases(rawAliases, bp) {
    const out = [];
    const seen = new Set();
    const pushItem = (alias, official, url) => {
      const off = String(official || alias || '').trim();
      const al = String(alias || '').trim();
      if (!off) return;
      const sig = off;
      if (seen.has(sig)) return;
      seen.add(sig);
      out.push({
        alias: al && al !== off ? al : '',
        official: off,
        url: String(url || '').trim() || buildLawSearchUrl(off),
      });
    };

    const ingest = (src) => {
      if (!src) return;
      if (Array.isArray(src)) {
        src.forEach((it) => {
          if (typeof it === 'string') {
            pushItem('', it, '');
          } else if (it && typeof it === 'object') {
            pushItem(
              it.alias || it.short || it.nickname || it.abbr || it.input || it.term || it.query_term || it.from || '',
              it.official_name || it.full_name || it.law_name || it.statute || it.official || it.to || it.name || it.title || '',
              it.url || it.law_url || it.link || ''
            );
          }
        });
      } else if (typeof src === 'object') {
        Object.entries(src).forEach(([k, v]) => {
          if (typeof v === 'string') {
            pushItem(k, v, '');
          } else if (v && typeof v === 'object') {
            pushItem(
              v.alias || v.short || k,
              v.official_name || v.full_name || v.law_name || v.official || v.name || k,
              v.url || v.law_url || v.link || ''
            );
          }
        });
      }
    };

    ingest(rawAliases);
    if (bp && typeof bp === 'object') {
      ingest(bp.law_aliases_resolved);
      ingest(bp.expanded_laws);
      ingest(bp.statutes);
      ingest(bp.related_laws);
      ingest(bp.laws);
    }
    return out;
  }

  function extractPermitGates(bp) {
    if (!bp || typeof bp !== 'object') return [];

    // Case A: backend provides structured 4-element gates array
    if (Array.isArray(bp.gates) && bp.gates.length) {
      return bp.gates.slice(0, 4).map((g, idx) => {
        const num = idx + 1;
        const defaultTitles = ['건축물 용도', '지목', '용도지역', '금지구역·치명적 함정'];
        const chips = [];
        toStringArray(g.allowed || g.required || g.preferred || g.ok || g.good || g.items, 'tags').forEach((t) => {
          chips.push({ text: t, tone: num === 4 ? 'danger' : 'good' });
        });
        toStringArray(g.caution || g.conditional || g.warn, 'tags').forEach((t) => {
          chips.push({ text: t, tone: 'warn' });
        });
        toStringArray(g.forbidden || g.blocked || g.prohibited || g.traps || g.exclude, 'tags').forEach((t) => {
          chips.push({ text: t, tone: 'danger' });
        });
        return {
          num,
          title: String(g.title || g.name || g.label || defaultTitles[idx] || `관문 ${num}`),
          chips,
          text: String(g.summary || g.description || g.detail || g.text || g.rule || '').trim(),
          caution: String(g.caution_note || g.warning || g.trap || g.note || '').trim(),
        };
      });
    }

    // Case B/C: nested object gates or flat fields on permit_blueprint
    const gMap = (bp.gates && typeof bp.gates === 'object' && !Array.isArray(bp.gates)) ? bp.gates : {};

    const pickGate = (num, title, nestedObj, goodVals, warnVals, dangerVals, textVal, cautionVal) => {
      const obj = (nestedObj && typeof nestedObj === 'object') ? nestedObj : {};
      const chips = [];
      const addChips = (vals, tone) => {
        toStringArray(vals, 'tags').forEach((t) => {
          if (!chips.some((c) => c.text === t)) chips.push({ text: t, tone });
        });
      };
      // If backend provides rich Korean summary sentences (e.g. permit_advisor.py gate1~4), keep readable lines instead of splitting!
      const rawAllowedStr = typeof obj.allowed === 'string' ? obj.allowed.trim() : '';
      const rawOptimalStr = typeof obj.optimal === 'string' ? obj.optimal.trim() : '';
      const rawCondStr = typeof obj.conditional === 'string' ? obj.conditional.trim() : '';
      const rawForbStr = typeof obj.forbidden === 'string' ? obj.forbidden.trim() : '';
      const rawItemsArr = Array.isArray(obj.items) ? obj.items.map((x) => String(x || '').trim()).filter(Boolean) : [];

      if (num === 4 && rawItemsArr.length) {
        const text = rawItemsArr.map((x) => `• ${x}`).join('\n');
        return { num, title: String(obj.title || obj.name || title), chips: [], text, caution: String(obj.warning || cautionVal || '').trim() };
      }
      if (rawAllowedStr || rawOptimalStr || rawCondStr || rawForbStr) {
        const lines = [];
        if (rawAllowedStr) lines.push(`✅ 허용: ${rawAllowedStr}`);
        if (rawOptimalStr) lines.push(`✅ 최적: ${rawOptimalStr}`);
        if (rawCondStr) lines.push(`⚠️ 조건부: ${rawCondStr}`);
        const caution = rawForbStr ? `불가: ${rawForbStr}` : String(obj.caution_note || obj.warning || cautionVal || '').trim();
        return { num, title: String(obj.title || obj.name || title), chips: [], text: lines.join('\n'), caution };
      }

      addChips(obj.allowed || obj.required || obj.preferred || obj.ok || obj.items || goodVals, num === 4 ? 'danger' : 'good');
      addChips(obj.caution || obj.conditional || obj.warn || warnVals, 'warn');
      addChips(obj.forbidden || obj.blocked || obj.prohibited || obj.traps || obj.exclude || dangerVals, 'danger');
      const text = String(obj.summary || obj.description || obj.detail || obj.text || textVal || '').trim();
      const caution = String(obj.caution_note || obj.warning || obj.trap || obj.note || cautionVal || '').trim();
      return { num, title: String(obj.title || obj.name || title), chips, text, caution };
    };

    const g1 = pickGate(
      1,
      '건축물 용도',
      gMap.gate1 || gMap.gate_1 || gMap.gate1_building || gMap.building_use || gMap.building || bp.gate1_building || bp.gate1 || bp.gate_1 || bp.gate_building,
      bp.allowed_building_uses || bp.required_building_uses || bp.building_uses || bp.building_use || bp.preferred_building_uses,
      bp.conditional_building_uses || bp.caution_building_uses,
      bp.prohibited_building_uses || bp.blocked_building_uses,
      bp.building_use_summary || bp.building_summary || bp.gate1_summary || '',
      bp.building_note || bp.building_use_note || ''
    );

    const g2 = pickGate(
      2,
      '지목',
      gMap.gate2 || gMap.gate_2 || gMap.gate2_jimok || gMap.jimok || bp.gate2_jimok || bp.gate2 || bp.gate_2 || bp.gate_jimok,
      bp.preferred_jimok || bp.allowed_jimok || bp.ok_jimok || bp.jimok,
      bp.caution_jimok || bp.conditional_jimok || bp.convertible_jimok,
      bp.blocked_jimok || bp.prohibited_jimok || bp.forbidden_jimok,
      bp.jimok_summary || bp.gate2_summary || '',
      bp.jimok_note || bp.farmland_note || ''
    );

    const g3 = pickGate(
      3,
      '용도지역',
      gMap.gate3 || gMap.gate_3 || gMap.gate3_zoning || gMap.zoning || gMap.use_zone || bp.gate3_prpos || bp.gate3_zoning || bp.gate3 || bp.gate_3 || bp.gate_zoning,
      bp.preferred_zones || bp.allowed_zones || bp.include_zones || bp.recommended_zones || bp.use_zones || bp.zoning,
      bp.caution_zones || bp.conditional_zones,
      bp.blocked_use_zones || bp.disallowed_zones,
      bp.zoning_summary || bp.gate3_summary || '',
      bp.zoning_note || ''
    );

    const g4 = pickGate(
      4,
      '금지구역·치명적 함정',
      gMap.gate4 || gMap.gate_4 || gMap.gate4_traps || gMap.prohibited || gMap.restrictions || gMap.traps || bp.gate4_traps || bp.gate4 || bp.gate_4 || bp.gate_traps,
      bp.prohibited_zones || bp.forbidden_zones || bp.exclude_zones,
      bp.trap_warnings || bp.caution_traps,
      bp.fatal_traps || bp.forbidden_traps || bp.traps || bp.hard_blocks || bp.prohibited_rights || bp.exclude_rights,
      bp.trap_summary || bp.prohibited_summary || bp.gate4_summary || '',
      bp.trap_note || bp.fatal_trap_note || bp.ordinance_warning || ''
    );

    const gates = [g1, g2, g3, g4];
    const hasAnyGateContent = gates.some((g) => g.chips.length || g.text || g.caution);
    return hasAnyGateContent ? gates : [];
  }

  function classifyPermitTier(ev) {
    const numTier = (ev && typeof ev.tier === 'number') ? ev.tier : Number(ev && ev.tier);
    if (numTier === 1) {
      return { tier: 'optimal', cls: 'pv-optimal', icon: '✅', defaultLabel: '적합 · 최우선' };
    }
    if (numTier === 2) {
      return { tier: 'conditional', cls: 'pv-conditional', icon: '⚠️', defaultLabel: '조건부 가능 · 조례/전용 확인' };
    }
    if (numTier === 3) {
      return { tier: 'check', cls: 'pv-check', icon: '🔍', defaultLabel: '토지이용계획 미조회 후보' };
    }
    const raw = String(
      (ev && (ev.level || ev.status || ev.grade || ev.verdict_code || ev.result || ev.verdict || ev.badge)) || ''
    ).trim().toLowerCase();
    // Check blocked & conditional BEFORE optimal because '부적합'/'조건부 적합' contain '적합'
    if (
      raw === 'blocked' || raw === 'fail' || raw === 'ineligible' || raw === 'reject' || raw === 'c' || raw === 'red'
      || raw.includes('부적합') || raw.includes('불가') || raw.includes('제외')
    ) {
      return {
        tier: 'blocked',
        cls: 'pv-blocked',
        icon: '⛔',
        defaultLabel: '인허가 부적합 위험',
      };
    }
    if (
      raw === 'conditional' || raw === 'cond' || raw === 'warn' || raw === 'caution' || raw === 'b' || raw === 'amber' || raw === 'yellow'
      || raw.includes('조건부') || raw.includes('전용') || raw.includes('조례')
    ) {
      return {
        tier: 'conditional',
        cls: 'pv-conditional',
        icon: '⚠️',
        defaultLabel: '조건부 가능 — 조례/전용 확인',
      };
    }
    if (
      raw === 'optimal' || raw === 'best' || raw === 'pass' || raw === 'a' || raw === 'green'
      || raw.includes('최적') || raw.includes('적합') || raw.includes('통과')
    ) {
      return {
        tier: 'optimal',
        cls: 'pv-optimal',
        icon: '✅',
        defaultLabel: '인허가 최적',
      };
    }
    return {
      tier: 'check',
      cls: 'pv-check',
      icon: '🔍',
      defaultLabel: '토지이용계획 확인 필요',
    };
  }

  function extractSigunguFromItem(item) {
    if (!item || typeof item !== 'object') return '';
    if (item.sigungu) return String(item.sigungu).trim();
    const addr = String(item.address || '').trim();
    if (!addr) return '';
    const tokens = addr.split(/\s+/).filter(Boolean);
    if (tokens.length >= 2) {
      const t1 = tokens[1];
      if (/[시군구]$/.test(t1)) return t1;
    }
    if (tokens.length >= 1 && /[시군구]$/.test(tokens[0])) return tokens[0];
    return '';
  }

  function renderPermitRowVerdict(item) {
    const ev = item && item.permit_eval;
    if (!ev || typeof ev !== 'object') return '';

    const meta = classifyPermitTier(ev);
    const rawLabel = String(ev.badge || ev.verdict_label || ev.label || ev.headline || ev.verdict || '').trim();
    const cleanLabel = rawLabel.replace(/^[✅⚠️🔍⛔]\s*/u, '') || meta.defaultLabel;
    const score = (ev.score !== undefined && ev.score !== null && Number.isFinite(Number(ev.score)))
      ? Number(ev.score)
      : null;

    const reasons = toStringArray(ev.reasons || ev.pass_reasons || ev.positives || ev.matched || ev.pros, 'lines');
    const warnings = toStringArray(ev.warnings || ev.cautions || ev.risks || ev.conditions || ev.checks || ev.blockers, 'lines');

    const sgg = String(ev.sigungu || extractSigunguFromItem(item) || '').trim();
    const bp = state.permitBlueprint || {};
    const ordKeyword = String(
      ev.ordinance_keyword || bp.ordinance_keyword || bp.ordinance_query || bp.business_name || bp.title || '건축 조례'
    ).trim();
    const ordQuery = sgg ? `${sgg} ${ordKeyword}`.trim() : ordKeyword;
    const ordUrl = String(ev.ordinance_url || ev.ordinance_link || '').trim() || buildOrdinanceSearchUrl(ordQuery);
    const ordBtnLabel = sgg ? `${sgg} 조례 ↗` : '해당 시·군·구 조례 ↗';

    return `
      <div class="permit-row-verdict ${meta.cls}" onclick="event.stopPropagation()">
        <div class="pv-top-line">
          <span class="pv-verdict-main">
            <span>${meta.icon} ${escapeHtml(cleanLabel)}</span>
            ${score !== null ? `<span class="pv-score-pill">${score}점</span>` : ''}
          </span>
          <a
            class="pv-ordinance-link"
            href="${escapeHtml(ordUrl)}"
            target="_blank"
            rel="noopener noreferrer"
            onclick="event.stopPropagation()"
            title="${escapeHtml(`${ordQuery} 법제처 자치법규 조회`)}"
          >${escapeHtml(ordBtnLabel)}</a>
        </div>
        ${(reasons.length || warnings.length) ? `
          <div class="pv-detail-list">
            ${reasons.slice(0, 3).map((r) => `<span class="pv-reason-item">✓ ${escapeHtml(r)}</span>`).join('')}
            ${warnings.slice(0, 3).map((w) => `<span class="pv-warn-item">⚠ ${escapeHtml(w)}</span>`).join('')}
          </div>
        ` : ''}
      </div>
    `;
  }

  function computePermitFilterCounts(statsObj, items) {
    const s = (statsObj && typeof statsObj === 'object') ? statsObj : {};
    const hasExplicit = (
      s.optimal !== undefined || s.optimal_count !== undefined || s.tier1_count !== undefined || s.pass_count !== undefined
      || s.conditional !== undefined || s.conditional_count !== undefined || s.tier2_count !== undefined
      || s.excluded !== undefined || s.excluded_count !== undefined || s.rejected_count !== undefined || s.filtered_out_count !== undefined
    );
    if (hasExplicit) {
      return {
        optimal: Number(s.optimal ?? s.optimal_count ?? s.tier1_count ?? s.best_count ?? s.pass_count ?? 0),
        conditional: Number(s.conditional ?? s.conditional_count ?? s.tier2_count ?? s.warn_count ?? s.caution_count ?? 0),
        check: Number(s.check ?? s.check_count ?? s.tier3_count ?? s.check_needed ?? s.unverified_count ?? s.review_count ?? 0),
        excluded: Number(s.excluded ?? s.excluded_count ?? s.rejected_count ?? s.filtered_out_count ?? s.blocked_count ?? 0),
        summaryText: String(s.summary_text || s.note || s.text || '').trim(),
      };
    }
    let optimal = 0;
    let conditional = 0;
    let check = 0;
    (Array.isArray(items) ? items : []).forEach((it) => {
      if (!it || !it.permit_eval) return;
      const t = classifyPermitTier(it.permit_eval).tier;
      if (t === 'optimal') optimal += 1;
      else if (t === 'conditional') conditional += 1;
      else if (t === 'check') check += 1;
    });
    return {
      optimal,
      conditional,
      check,
      excluded: Number(s.excluded ?? s.excluded_count ?? 0),
      summaryText: '',
    };
  }

  function renderPermitAdvisorCard(data) {
    const mount = el.permitAdvisorMount || document.getElementById('permitAdvisorMount');
    if (!mount) return;

    const bp = state.permitBlueprint;
    const aliases = normalizeLawAliases(state.lawAliasesResolved, bp);

    if ((!bp || typeof bp !== 'object') && !aliases.length) {
      mount.classList.add('hidden');
      mount.innerHTML = '';
      return;
    }

    const hasBlueprint = Boolean(bp && typeof bp === 'object');
    const title = hasBlueprint
      ? String(bp.business_name || bp.title || bp.label || bp.permit_title || bp.name || '업종·인허가 4관문 법률 브리핑').trim()
      : '법령 약칭 자동 해석 · 토지이용 규제 조회';
    const subtitle = hasBlueprint
      ? String(bp.summary_one_liner || bp.subtitle || bp.summary || bp.headline || bp.description || bp.legal_basis || '').trim()
      : '검색어의 법률 약칭을 정식 법령명으로 자동 확장하여 토지이용계획·인허가 조건을 검증했습니다.';

    const gates = hasBlueprint ? extractPermitGates(bp) : [];
    const notes = hasBlueprint
      ? mergeStringArrays(
          [
            bp.facility_notes,
            bp.side_business_notes,
            bp.side_businesses,
            bp.operational_notes,
            bp.extra_notes,
            bp.checklist,
            bp.tips,
            bp.notes,
          ],
          'lines'
        )
      : [];
    const departments = hasBlueprint
      ? mergeStringArrays(
          [bp.check_depts, bp.departments, bp.municipal_departments, bp.required_departments, bp.check_departments, bp.dept_checklist, bp.offices],
          'tags'
        )
      : [];

    const regionPrefix = [state.region, state.sigungu].filter(Boolean).join(' ');
    const firstOrdKw = (hasBlueprint && Array.isArray(bp.ordinance_keywords) && bp.ordinance_keywords[0])
      ? String(bp.ordinance_keywords[0]).trim()
      : '';
    const ordQuery = hasBlueprint
      ? String(bp.ordinance_query || bp.ordinance_keyword || (firstOrdKw ? `${regionPrefix} ${firstOrdKw}` : `${regionPrefix} ${title} 조례`)).trim()
      : String(`${regionPrefix} ${aliases[0] ? aliases[0].official : ''} 조례`).trim();
    const ordUrl = (hasBlueprint && (bp.ordinance_url || bp.ordinance_link))
      ? String(bp.ordinance_url || bp.ordinance_link)
      : buildOrdinanceSearchUrl(ordQuery);

    const counts = computePermitFilterCounts(state.permitStats, state.properties);
    const showLiveBar = hasBlueprint && (
      counts.summaryText || counts.optimal > 0 || counts.conditional > 0 || counts.check > 0 || counts.excluded > 0
    );
    const isCollapsed = Boolean(state.permitCardCollapsed);
    const hasCollapsibleBody = gates.length > 0 || notes.length > 0 || departments.length > 0;

    mount.classList.remove('hidden');
    mount.innerHTML = `
      <section class="permit-advisor-card" aria-label="4관문 인허가·법령 브리핑">
        <div class="permit-advisor-head">
          <div class="permit-head-top">
            <div class="permit-head-title-wrap">
              <span class="permit-head-kicker">⚖️ ${hasBlueprint ? '4관문 인허가 법률 브리핑 · 토지이용계획 교차검증' : '법제처 정식 법령 자동 해석'}</span>
              <h3 class="permit-head-title">${escapeHtml(title)}</h3>
              ${subtitle ? `<p class="permit-head-sub">${escapeHtml(subtitle)}</p>` : ''}
            </div>
            ${hasCollapsibleBody ? `
              <button type="button" class="permit-toggle-btn" id="btnTogglePermitCard" aria-expanded="${isCollapsed ? 'false' : 'true'}">
                <span>${isCollapsed ? '4관문 브리핑 펼치기 ▼' : '접기 ▲'}</span>
              </button>
            ` : ''}
          </div>
          ${aliases.length ? `
            <div class="permit-law-badges" aria-label="관련 정식 법령 링크">
              ${aliases.map((a) => `
                <a class="permit-law-badge" href="${escapeHtml(a.url)}" target="_blank" rel="noopener noreferrer" title="법제처 국가법령정보센터에서 원문 보기">
                  ${a.alias ? `<span class="permit-law-alias">${escapeHtml(a.alias)}</span><span class="permit-law-arrow">→</span>` : ''}
                  <span>${escapeHtml(a.official)}</span>
                  <span class="permit-law-arrow">↗</span>
                </a>
              `).join('')}
            </div>
          ` : ''}
        </div>

        ${showLiveBar ? `
          <div class="permit-live-bar">
            <div class="permit-live-summary">
              <span>실제 DB 4관문 통과:</span>
              ${counts.summaryText
                ? `<strong>${escapeHtml(counts.summaryText)}</strong>`
                : `
                    <span class="permit-stat-pill is-opt">✅ 최적 ${counts.optimal.toLocaleString('ko-KR')}건</span>
                    <span class="permit-stat-pill is-cond">⚠️ 조건부 ${counts.conditional.toLocaleString('ko-KR')}건</span>
                    ${counts.check > 0 ? `<span class="permit-stat-pill is-check">🔍 확인필요 ${counts.check.toLocaleString('ko-KR')}건</span>` : ''}
                    ${counts.excluded > 0 ? `<span class="permit-stat-pill is-exc">⛔ 부적합(위반건축물·맹지·금지구역) ${counts.excluded.toLocaleString('ko-KR')}건 자동 제외</span>` : ''}
                  `}
            </div>
            ${!hasCollapsibleBody ? `
              <a class="permit-ordinance-btn" href="${escapeHtml(ordUrl)}" target="_blank" rel="noopener noreferrer">🏛 법제처 자치법규·조례 조회 ↗</a>
            ` : ''}
          </div>
        ` : ''}

        ${(hasCollapsibleBody && !isCollapsed) ? `
          <div class="permit-advisor-body">
            ${gates.length ? `
              <div class="permit-gates-grid">
                ${gates.map((g) => `
                  <div class="permit-gate-box gate-${g.num}">
                    <div class="permit-gate-title">
                      <span class="permit-gate-num">${g.num}</span>
                      <span>${escapeHtml(g.title)}</span>
                    </div>
                    ${g.chips.length ? `
                      <div class="permit-gate-chips">
                        ${g.chips.map((c) => `<span class="permit-gate-chip is-${c.tone}">${escapeHtml(c.text)}</span>`).join('')}
                      </div>
                    ` : ''}
                    ${g.text ? `<p class="permit-gate-text" style="white-space:pre-line;">${escapeHtml(g.text)}</p>` : ''}
                    ${g.caution ? `<div class="permit-gate-caution">⚠ ${escapeHtml(g.caution)}</div>` : ''}
                  </div>
                `).join('')}
              </div>
            ` : ''}

            ${notes.length ? `
              <div class="permit-notes-row">
                <strong>💡 시설 기준 · 부대사업 체크포인트</strong>
                <ul class="permit-notes-list">
                  ${notes.map((n) => `<li>${escapeHtml(n)}</li>`).join('')}
                </ul>
              </div>
            ` : ''}

            <div class="permit-dept-bar">
              <div class="permit-dept-left">
                <span>🏛 입찰 전 필수 확인 부서:</span>
                ${departments.length
                  ? departments.map((d) => `<span class="permit-dept-pill">${escapeHtml(d)}</span>`).join('')
                  : '<span class="permit-dept-pill">건축과</span><span class="permit-dept-pill">환경과</span><span class="permit-dept-pill">허가민원과</span>'}
              </div>
              <a class="permit-ordinance-btn" href="${escapeHtml(ordUrl)}" target="_blank" rel="noopener noreferrer" title="법제처 자치법규정보시스템에서 관할 시·군·구 조례 원문 조회">
                <span>📜 법제처 자치법규·조례 검색 ↗</span>
              </a>
            </div>
          </div>
        ` : ''}
      </section>
    `;

    mount.querySelector('#btnTogglePermitCard')?.addEventListener('click', () => {
      state.permitCardCollapsed = !state.permitCardCollapsed;
      renderPermitAdvisorCard(data);
    });
  }

  function renderRelaxedSearchBanner() {
    const banner = el.relaxedSearchBanner || document.getElementById('relaxedSearchBanner');
    if (!banner) return;
    if (state.lastRelaxed && state.lastRelaxedNote) {
      banner.classList.remove('hidden');
      banner.innerHTML = `
        <div>
          <strong>🤖 AI 조건 자동 확장 안내:</strong>
          <span>${escapeHtml(state.lastRelaxedNote)}</span>
        </div>
        <button type="button" id="btnDismissRelaxedReset" class="btn btn-outline btn-sm">검색 초기화</button>
      `;
      banner.querySelector('#btnDismissRelaxedReset')?.addEventListener('click', () => resetAllFilters());
    } else {
      banner.classList.add('hidden');
      banner.innerHTML = '';
    }
  }

  function renderRoadExpandBanner() {
    if (!el.roadExpandBanner) return;
    const eff = state.lastEffectiveFilters || {};
    const funnel = state.lastFunnel || {};
    const isConfirmedOnly = window.RoadUI
      ? window.RoadUI.isCarRoadFilter(eff.road_status)
      : (eff.road_status === '접도(차량가능)' || eff.road_status === '접도 확인');
    const narrowCnt = Number(funnel.road_narrow_count || 0);
    const unknownCnt = Number(funnel.road_unknown_count || 0);
    if (isConfirmedOnly && state.properties.length < 10 && (unknownCnt > 0 || narrowCnt > 0)) {
      const roadNote = window.RoadUI
        ? window.RoadUI.formatFunnelRoadNote(funnel)
        : [
            narrowCnt > 0 ? `세로(차량불가) ${narrowCnt.toLocaleString('ko-KR')}건` : '',
            unknownCnt > 0 ? `정보 미기재 ${unknownCnt.toLocaleString('ko-KR')}건` : '',
          ].filter(Boolean).join(' · ');
      el.roadExpandBanner.classList.remove('hidden');
      el.roadExpandBanner.innerHTML = `
        <span>차량 진입 가능 접도 물건이 <strong>${state.properties.length}건</strong>입니다. (${escapeHtml(roadNote)} 별도 존재)</span>
        <div style="display:flex;gap:6px;flex-wrap:wrap;">
          ${narrowCnt > 0 ? '<button type="button" id="btnExpandRoadNarrow" class="btn btn-sm btn-road-expand">세로(차량불가) 포함 보기</button>' : ''}
          ${unknownCnt > 0 ? '<button type="button" id="btnExpandRoadUnknown" class="btn btn-sm btn-road-expand">도로 정보 미기재 물건도 함께 보기 (맹지만 제외)</button>' : ''}
        </div>
      `;
      const btnNarrow = document.getElementById('btnExpandRoadNarrow');
      if (btnNarrow) {
        btnNarrow.addEventListener('click', () => {
          state.roadStatus = '접도 전체';
          if (el.roadStatusSelect) el.roadStatusSelect.value = '접도 전체';
          loadProperties();
        });
      }
      const btn = document.getElementById('btnExpandRoadUnknown');
      if (btn) {
        btn.addEventListener('click', () => {
          state.roadStatus = 'exclude_blind';
          if (el.roadStatusSelect) el.roadStatusSelect.value = 'exclude_blind';
          loadProperties();
        });
      }
    } else {
      el.roadExpandBanner.classList.add('hidden');
      el.roadExpandBanner.innerHTML = '';
    }
  }

  function renderPropertyTable() {
    if (!state.properties.length) {
      const funnel = state.lastFunnel;
      const steps = funnel && Array.isArray(funnel.steps) ? funnel.steps : [];
      const funnelHasFavorites = steps.some((s) => String((s && s.label) || '').includes('관심물건'));
      const isFavoritesEmpty = state.activeTab === 'favorites' || funnelHasFavorites;

      const effRoad = state.lastEffectiveFilters?.road_status;
      const isCarFilter = window.RoadUI
        ? window.RoadUI.isCarRoadFilter(effRoad)
        : (effRoad === '접도(차량가능)' || effRoad === '접도 확인');
      const narrowCnt = Number(funnel?.road_narrow_count || 0);
      const unknownCnt = Number(funnel?.road_unknown_count || 0);
      const roadNote = window.RoadUI
        ? window.RoadUI.formatFunnelRoadNote(funnel)
        : [
            narrowCnt > 0 ? `세로(차량불가) ${narrowCnt.toLocaleString('ko-KR')}건` : '',
            unknownCnt > 0 ? `정보 미기재 ${unknownCnt.toLocaleString('ko-KR')}건` : '',
            Number(funnel?.road_blind_count || 0) > 0 ? `맹지 ${Number(funnel.road_blind_count).toLocaleString('ko-KR')}건` : '',
          ].filter(Boolean).join(' · ');
      const preSafetyCnt = Number(funnel?.pre_safety_count || 0);
      const isSafetyZero = funnel?.safety_mode === 'safe' && preSafetyCnt > 0;
      const funnelLine = steps.length > 1
        ? `<div class="empty-funnel-box">
             <div class="empty-funnel-title">조건별 필터링 단계 진단</div>
             <div class="empty-funnel-steps">${steps.map((s) => `<span class="funnel-step">${escapeHtml(s.label)} <strong>${Number(s.count).toLocaleString('ko-KR')}건</strong></span>`).join(' <span class="funnel-arrow">→</span> ')}</div>
             ${isSafetyZero
               ? `<div class="empty-funnel-action">
                    <span>※ 고위험·다수유찰(5회↑) 제외 조건으로 <strong>${preSafetyCnt.toLocaleString('ko-KR')}건</strong>이 숨겨졌습니다.</span>
                    <button type="button" class="btn btn-sm btn-primary" data-expand-safety-all="1">주의·다수유찰 물건 ${preSafetyCnt.toLocaleString('ko-KR')}건 함께 보기</button>
                  </div>`
               : ''}
             ${isCarFilter && (unknownCnt > 0 || narrowCnt > 0)
               ? `<div class="empty-funnel-action">
                    <span>※ 제외된 도로 조건 물건: <strong>${escapeHtml(roadNote)}</strong></span>
                    <div style="display:flex;gap:6px;flex-wrap:wrap;">
                      ${narrowCnt > 0 ? '<button type="button" class="btn btn-sm btn-road-expand" data-expand-road-narrow="1">세로(차량불가) 포함 보기</button>' : ''}
                      ${unknownCnt > 0 ? '<button type="button" class="btn btn-sm btn-road-expand" data-expand-road-unknown="1">도로 정보 미기재 물건도 함께 보기 (맹지만 제외)</button>' : ''}
                    </div>
                  </div>`
               : ''}
           </div>`
        : '';

      const escapeBtnHtml = isFavoritesEmpty
        ? `<div class="empty-escape-side">
             <button type="button" id="btnEscapeEmptyToAll" class="btn btn-primary empty-escape-btn">전체 물건 보기</button>
           </div>`
        : '';

      const emptyMsgText = isFavoritesEmpty && state.activeTab === 'favorites'
        ? '관심물건으로 등록된 물건이 없습니다. 목록 좌측 하트(❤️)를 눌러 관심물건을 저장해 보세요.'
        : state.activeTab === 'closed'
          ? '낙찰·종결된 물건이 아직 없거나 현재 검색 조건에 해당하는 낙찰 물건이 없습니다.'
          : '조건에 맞는 경매·공매 물건이 없습니다.';

      const emptyHtml = `
        <div>${emptyMsgText}</div>
        ${(funnelLine || escapeBtnHtml)
          ? `<div class="empty-diag-row">${funnelLine}${escapeBtnHtml}</div>`
          : ''}
      `;

      el.propertyTableBody.innerHTML = `
        <tr><td colspan="4" class="table-empty">${emptyHtml}</td></tr>
      `;
      const escapeAllBtn = document.getElementById('btnEscapeEmptyToAll');
      if (escapeAllBtn) {
        escapeAllBtn.addEventListener('click', () => {
          switchTab('search', { skipLoad: true });
          resetAllFilters();
        });
      }
      const expandSafetyBtn = el.propertyTableBody.querySelector('[data-expand-safety-all]');
      if (expandSafetyBtn) {
        expandSafetyBtn.addEventListener('click', () => {
          state.safetyModeOverride = 'all';
          loadProperties();
        });
      }
      const expandNarrowBtn = el.propertyTableBody.querySelector('[data-expand-road-narrow]');
      if (expandNarrowBtn) {
        expandNarrowBtn.addEventListener('click', () => {
          state.roadStatus = '접도 전체';
          if (el.roadStatusSelect) el.roadStatusSelect.value = '접도 전체';
          loadProperties();
        });
      }
      const expandBtn = el.propertyTableBody.querySelector('[data-expand-road-unknown]');
      if (expandBtn) {
        expandBtn.addEventListener('click', () => {
          state.roadStatus = 'exclude_blind';
          if (el.roadStatusSelect) el.roadStatusSelect.value = 'exclude_blind';
          loadProperties();
        });
      }
      const pgBarEmpty = document.getElementById('tablePaginationBar');
      if (pgBarEmpty) {
        pgBarEmpty.classList.add('hidden');
        pgBarEmpty.style.display = 'none';
      }
      return;
    }

    const pageSize = state.pageSize || 20;
    const totalCount = Number(state.totalCount || state.properties.length);
    const totalPages = Math.max(1, Number(state.totalPages || Math.ceil(totalCount / pageSize)));
    state.currentPage = Math.max(1, Math.min(totalPages, state.currentPage || 1));
    const pageItems = state.properties.length > pageSize
      ? state.properties.slice((state.currentPage - 1) * pageSize, state.currentPage * pageSize)
      : state.properties;
    renderFavoritesScheduleBoard(state.properties);
    el.propertyTableBody.innerHTML = pageItems.map(renderPropertyRowHtml).join('');

    const pgBar = document.getElementById('tablePaginationBar');
    const pgInfo = document.getElementById('tablePageInfo');
    const btnPrev = document.getElementById('btnPagePrev');
    const btnNext = document.getElementById('btnPageNext');
    if (pgBar && pgInfo && btnPrev && btnNext) {
      if (totalCount > pageSize) {
        pgBar.classList.remove('hidden');
        pgBar.style.display = 'flex';
        pgInfo.textContent = `${state.currentPage} / ${totalPages} 페이지 (총 ${totalCount.toLocaleString('ko-KR')}건)`;
        btnPrev.disabled = state.currentPage <= 1;
        btnNext.disabled = state.currentPage >= totalPages;
      } else {
        pgBar.classList.add('hidden');
        pgBar.style.display = 'none';
      }
    }
  }

  function syncMisgoSidebarControls() {
    document.querySelectorAll('#quickPtypeGroup .mf-chip').forEach((b) => {
      b.classList.toggle('active', (b.dataset.quickPtype || '') === (state.propertyType || ''));
    });
    document.querySelectorAll('#quickPriceGroup .mf-chip').forEach((b) => {
      b.classList.toggle('active', String(b.dataset.quickPrice || '') === String(state.maxPrice || ''));
    });
    document.querySelectorAll('#mainRegionChips [data-quick-region]').forEach((b) => {
      b.classList.toggle('active', (b.dataset.quickRegion || '') === (state.region || ''));
    });
    const curSort = state.sortBy || 'grade_price';
    document.querySelectorAll('#quickSortTabs .sort-tab').forEach((b) => {
      if (b.dataset.sortReset === '1') {
        b.classList.toggle('active', curSort === 'grade_price');
        return;
      }
      const firstKey = b.dataset.first || '';
      const secondKey = b.dataset.second || '';
      const baseLbl = b.dataset.label || '';
      const arrowEl = b.querySelector('.sort-arrow');
      const isFirst = curSort === firstKey || (firstKey === 'sale_date_asc' && curSort === 'sale_date');
      const isSecond = curSort === secondKey;
      b.classList.toggle('active', isFirst || isSecond);
      if (arrowEl) {
        if (isFirst) {
          arrowEl.textContent = firstKey.endsWith('_asc') ? '↑' : '↓';
        } else if (isSecond) {
          arrowEl.textContent = secondKey.endsWith('_asc') ? '↑' : '↓';
        } else {
          arrowEl.textContent = '↕';
        }
      }
      if (baseLbl) {
        if (isFirst) {
          b.title = `${baseLbl}: 현재 ${firstKey.endsWith('_asc') ? '낮은/임박순(↑)' : '높은/많은순(↓)'} — 다시 누르면 반대순`;
        } else if (isSecond) {
          b.title = `${baseLbl}: 현재 ${secondKey.endsWith('_asc') ? '낮은/적은순(↑)' : '높은/늦은순(↓)'} — 다시 누르면 원래대로`;
        } else {
          b.title = `${baseLbl}: 클릭 시 오름차순/내림차순 → 반대순 → 원래대로`;
        }
      }
    });
    const curShare = state.shareFilter || 'all';
    document.querySelectorAll('#quickShareFilterGroup .qshare-btn').forEach((b) => {
      const val = b.dataset.qshare || 'all';
      b.classList.toggle('active', val === curShare);
      b.classList.toggle('is-exc', val === 'exclude_share' && curShare === 'exclude_share');
      b.classList.toggle('is-only', val === 'share_only' && curShare === 'share_only');
    });
    const chkNoShare = document.getElementById('chkQuickNoShare');
    if (chkNoShare) chkNoShare.checked = state.shareFilter === 'exclude_share';
    const chkNoBlind = document.getElementById('chkQuickNoBlind');
    if (chkNoBlind) chkNoBlind.checked = state.roadStatus === 'exclude_blind';
    const chkCarRoad = document.getElementById('chkQuickCarRoad');
    if (chkCarRoad) chkCarRoad.checked = state.roadStatus === '접도(차량가능)';
    const chkNoNongchi = document.getElementById('chkQuickNoNongchi');
    if (chkNoNongchi) chkNoNongchi.checked = state.farmlandCert === 'false';
  }

  /* ------------------------------------------------------------------------
     Favorite Toggle (POST /api/properties/{id}/favorite)
     ------------------------------------------------------------------------ */

  async function toggleFavoriteProperty(propId) {
    try {
      const updated = await apiFetch(`/api/properties/${propId}/favorite`, { method: 'POST' });
      const newFav = Boolean(updated && updated.is_favorite);

      // Update local state immediately
      state.properties = state.properties.map((p) => (p.id === propId ? { ...p, is_favorite: newFav ? 1 : 0 } : p));
      state.redev.items = (state.redev.items || []).map((p) => (p.id === propId ? { ...p, is_favorite: newFav ? 1 : 0 } : p));
      if (state.selectedDetail && state.selectedDetail.id === propId) {
        state.selectedDetail = { ...state.selectedDetail, is_favorite: newFav ? 1 : 0 };
        if (state.detailOpen) {
          renderPropertyDetail(state.selectedDetail);
        }
      }

      if (state.activeTab === 'favorites' && !newFav) {
        await loadProperties();
      } else {
        renderPropertyTable();
        if (state.activeTab === 'redev') {
          renderRedevPropertyTable();
        }
        if (state.activeTab === 'map') {
          renderMapPins();
          if (state.mapSelectedId === propId) {
            const found = state.properties.find((p) => p.id === propId);
            if (found) renderMapPreviewCard(found);
          }
        }
      }
      refreshFavoriteCount();
      showToast(newFav ? '관심물건에 등록되었습니다.' : '관심물건에서 해제되었습니다.', 'info');
    } catch (err) {
      showToast(`관심물건 변경 실패: ${err.message}`, 'error');
    }
  }

  /* ------------------------------------------------------------------------
     Feature A: Madang-Style Full 3-Column Property Detail View
     ------------------------------------------------------------------------ */

  let detailScrollHandler = null;

  function destroyDetailMiniMap() {
    if (state.missgoMiniMap) {
      try {
        state.missgoMiniMap.destroy();
      } catch {
        // Ignore cleanup error
      }
      state.missgoMiniMap = null;
    }
    if (state.detailMiniMap) {
      try {
        state.detailMiniMap.remove();
      } catch {
        // Ignore leaflet cleanup error
      }
      state.detailMiniMap = null;
    }
  }

  function detachDetailScrollspy() {
    if (detailScrollHandler) {
      window.removeEventListener('scroll', detailScrollHandler);
      detailScrollHandler = null;
    }
  }

  function closeDetailPage(options = {}) {
    destroyDetailMiniMap();
    detachDetailScrollspy();
    state.detailOpen = false;
    state.selectedId = null;
    el.detailPageView.classList.add('hidden');

    if (options.skipRestore) return;

    const prevTab = state.previousViewTab || 'search';
    state.activeTab = prevTab;
    if (!options.fromHistory) {
      pushAppHistory(prevTab, null, false);
    }
    el.navTabs.forEach((btn) => {
      const isAct = btn.dataset.tab === prevTab;
      btn.classList.toggle('active', isAct);
      btn.setAttribute('aria-selected', String(isAct));
    });

    if (prevTab === 'map') {
      el.mapView.classList.remove('hidden');
      setTimeout(() => {
        if (state.leafletMap) state.leafletMap.invalidateSize();
      }, 50);
    } else if (prevTab === 'redev') {
      el.redevSection.classList.remove('hidden');
      renderRedevPropertyTable();
      setTimeout(() => {
        if (window.RedevMapV2) window.RedevMapV2.invalidateSize();
      }, 50);
    } else if (prevTab === 'calendar') {
      el.calendarView.classList.remove('hidden');
    } else if (prevTab === 'saju') {
      const sajuEl = document.getElementById('sajuView');
      if (sajuEl) sajuEl.classList.remove('hidden');
    } else {
      el.searchView.classList.remove('hidden');
      renderPropertyTable();
    }
    window.scrollTo({ top: state.previousScrollY || 0, behavior: 'instant' });
  }

  async function selectProperty(propId, options = {}) {
    if (!state.detailOpen) {
      state.previousViewTab = state.activeTab || 'search';
      state.previousScrollY = window.scrollY || 0;
    }
    state.detailOpen = true;
    state.selectedId = propId;
    if (!options.fromHistory) {
      pushAppHistory(state.previousViewTab || state.activeTab || 'search', propId, false);
    }

    el.searchView.classList.add('hidden');
    el.mapView.classList.add('hidden');
    el.redevSection.classList.add('hidden');
    el.calendarView.classList.add('hidden');
    const sajuElOpen = document.getElementById('sajuView');
    if (sajuElOpen) sajuElOpen.classList.add('hidden');
    el.detailPageView.classList.remove('hidden');
    el.detailPageBody.innerHTML = '<div class="cal-empty" style="grid-column: 1 / -1;">상세 권리분석 리포트를 불러오는 중입니다...</div>';
    window.scrollTo({ top: 0, behavior: 'instant' });

    try {
      const detail = await apiFetch(`/api/properties/${propId}`);
      state.selectedDetail = detail;
      renderPropertyDetail(detail);

      // Increment view count (POST /api/properties/{id}/view)
      apiFetch(`/api/properties/${propId}/view`, { method: 'POST' })
        .then((res) => {
          if (res && typeof res.view_count === 'number') {
            if (state.selectedDetail && state.selectedDetail.id === propId) {
              state.selectedDetail.view_count = res.view_count;
            }
            const pill = document.getElementById('detailViewCountPill');
            if (pill) {
              pill.innerHTML = `⚡ 총 조회수 <strong>${res.view_count.toLocaleString('ko-KR')}</strong>회`;
            }
          }
        })
        .catch(() => {
          // Non-fatal if view endpoint is unavailable
        });

      // Live survival verification & 공매재산명세서 auto-sync for Onbid items
      if ((detail.source || '').includes('온비드')) {
        apiFetch(`/api/properties/${propId}/sync-onbid-docs`, { method: 'POST' })
          .then((ores) => {
            if (!ores || !ores.ok || state.selectedId !== propId) return;
            if (ores.property) {
              state.selectedDetail = ores.property;
              renderPropertyDetail(ores.property);
            }
            const slot = document.getElementById('detailClosedWarningSlot');
            if (ores.is_closed && slot) {
              const vDate = ores.verified_at ? new Date(ores.verified_at) : new Date();
              const vStr = Number.isNaN(vDate.getTime())
                ? String(ores.verified_at || '')
                : `${vDate.getFullYear()}-${String(vDate.getMonth() + 1).padStart(2, '0')}-${String(vDate.getDate()).padStart(2, '0')} ${String(vDate.getHours()).padStart(2, '0')}:${String(vDate.getMinutes()).padStart(2, '0')}`;
              slot.innerHTML = `
                <div class="closed-listing-alert" style="background:#fef2f2;border:2px solid #ef4444;border-radius:12px;padding:14px 18px;margin-bottom:14px;color:#991b1b;font-weight:700;display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
                  <div>
                    <div>🔴 온비드 실시간 확인: 이미 낙찰·종결된 물건입니다 (${escapeHtml(ores.status || '낙찰/종결')}) — 확인시각 ${escapeHtml(vStr)}</div>
                    <div style="font-size:12px;font-weight:500;color:#b91c1c;margin-top:3px;">${escapeHtml(ores.reason || '진행중 목록에서 즉시 제외되어 [낙찰된 물건보기] 탭으로 이동했습니다.')}</div>
                  </div>
                  <button type="button" id="btnGoClosedFromAlert" class="btn btn-sm" style="background:#b91c1c;color:#fff;border:none;font-weight:700;">🏷️ 낙찰된 물건보기 →</button>
                </div>
              `;
              document.getElementById('btnGoClosedFromAlert')?.addEventListener('click', () => switchTab('closed'));
              if (state.activeTab !== 'closed') {
                state.properties = state.properties.filter((p) => p.id !== propId);
                renderPropertyTable();
              }
              if (window.SajuLandUI && typeof window.SajuLandUI.removeClosedItem === 'function') {
                window.SajuLandUI.removeClosedItem(propId);
              }
              loadStats();
              showToast('이미 낙찰·종결된 물건으로 확인되어 진행중 목록에서 제외하고 [낙찰된 물건보기]로 이동했습니다.', 'warning');
            } else if (ores.prior_win_notice && slot) {
              slot.innerHTML = `
                <div style="background:#fffbeb;border:2px solid #f59e0b;border-radius:12px;padding:13px 16px;margin-bottom:14px;color:#92400e;font-weight:700;font-size:13px;">
                  ⚠ ${escapeHtml(ores.prior_win_notice)}
                </div>
              `;
            }
          })
          .catch(() => {
            // Non-fatal
          });
      }
      if ((detail.source || '').includes('대법원')) {
        apiFetch(`/api/properties/${propId}/verify-live`, { method: 'POST' })
          .then((vres) => {
            if (!vres || state.selectedId !== propId) return;
            if (state.selectedDetail) {
              if (vres.status) state.selectedDetail.status = vres.status;
              if (vres.verified_at) state.selectedDetail.live_verified_at = vres.verified_at;
            }
            if (vres.is_closed) {
              const slot = document.getElementById('detailClosedWarningSlot');
              const vDate = vres.verified_at ? new Date(vres.verified_at) : new Date();
              const vStr = Number.isNaN(vDate.getTime())
                ? String(vres.verified_at || '')
                : `${vDate.getFullYear()}-${String(vDate.getMonth() + 1).padStart(2, '0')}-${String(vDate.getDate()).padStart(2, '0')} ${String(vDate.getHours()).padStart(2, '0')}:${String(vDate.getMinutes()).padStart(2, '0')}`;
              if (slot) {
                slot.innerHTML = `
                  <div class="closed-listing-alert" style="background:#fef2f2;border:2px solid #ef4444;border-radius:12px;padding:14px 18px;margin-bottom:14px;color:#991b1b;font-weight:700;display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
                    <span>🔴 이미 낙찰·취하·종결된 물건입니다 (${escapeHtml(vres.status || '종결')}) — 확인시각 ${escapeHtml(vStr)}</span>
                    <span style="font-size:12px;font-weight:500;color:#b91c1c;">${escapeHtml(vres.reason || '대법원 실시간 확인 완료')}</span>
                  </div>
                `;
              }
              const badge = document.querySelector('#detailPageBody .madang-summary-header .status-badge');
              if (badge) badge.textContent = vres.status || '낙찰/종결';
              if (state.activeTab !== 'closed') {
                state.properties = state.properties.filter((p) => p.id !== propId);
                renderPropertyTable();
              }
              if (window.SajuLandUI && typeof window.SajuLandUI.removeClosedItem === 'function') {
                window.SajuLandUI.removeClosedItem(propId);
              }
              loadStats();
              showToast('이미 낙찰·취하·종결된 물건으로 확인되어 [낙찰된 물건보기]로 분리되었습니다.', 'warning');
            }
          })
          .catch(() => {
            // Non-fatal
          });
      }
      // Auto-fetch deep parcel intel (owner type, co-owners, adjacent road ownership, urban planned roads, applicable laws)
      apiFetch(`/api/properties/${propId}/deep-parcel-intel`)
        .then((intelRes) => {
          if (!intelRes || state.selectedId !== propId) return;
          const intelPayload = intelRes.intel || intelRes.parcel_intel || intelRes;
          if (intelRes.property) {
            const pNew = intelRes.property;
            const prevPrecs = Array.isArray(detail.precedents) ? detail.precedents.length : 0;
            const newPrecs = Array.isArray(pNew.precedents) ? pNew.precedents.length : 0;
            const prevReasons = Array.isArray(detail.signal_reasons) ? detail.signal_reasons.length : 0;
            const newReasons = Array.isArray(pNew.signal_reasons) ? pNew.signal_reasons.length : 0;
            if (
              pNew.signal_grade !== detail.signal_grade ||
              pNew.signal_score !== detail.signal_score ||
              pNew.road_status !== detail.road_status ||
              newPrecs !== prevPrecs ||
              newReasons !== prevReasons
            ) {
              state.selectedDetail = pNew;
              state.currentDetail = pNew;
              renderPropertyDetail(pNew);
            }
          }
          renderDetailParcelIntelCard(intelPayload, state.selectedDetail || detail);
        })
        .catch(() => {
          // Graceful fallback to legacy /road-audit when deep-parcel-intel is unavailable
          const card = document.getElementById('detailParcelIntelCard');
          if (['임야', '토지', '농지'].includes(String(detail.property_type || ''))) {
            apiFetch(`/api/properties/${propId}/road-audit`)
              .then((raRes) => {
                if (!raRes || !raRes.ok || !raRes.audit || state.selectedId !== propId) {
                  if (card) card.innerHTML = '';
                  return;
                }
                state.currentRoadAudit = raRes.audit;
                renderRoadLegalAuditCard(raRes.audit);
                if (card) card.innerHTML = '';
              })
              .catch(() => {
                if (card) card.innerHTML = '';
              });
          } else if (card) {
            card.innerHTML = '';
          }
        });
    } catch (err) {
      el.detailPageBody.innerHTML = `<div class="cal-empty" style="grid-column: 1 / -1;">상세 조회 실패: ${escapeHtml(err.message)}</div>`;
      showToast(`상세 조회 실패: ${err.message}`, 'error');
    }
  }

  function synthesizeRounds(prop) {
    const appPrice = Number(prop.appraisal_price || 0);
    const minPrice = Number(prop.min_price || appPrice);
    const failCount = Math.max(0, Math.min(8, Number(prop.fail_count ?? 0)));
    const totalRounds = failCount + 1;
    const baseDate = prop.sale_date ? new Date(`${String(prop.sale_date).slice(0, 10)}T00:00:00`) : new Date(`${TODAY_STR}T00:00:00`);
    const validBase = Number.isNaN(baseDate.getTime()) ? new Date(`${TODAY_STR}T00:00:00`) : baseDate;

    const rounds = [];
    for (let i = 0; i < totalRounds; i++) {
      const roundNum = i + 1;
      const isLast = i === totalRounds - 1;
      const d = new Date(validBase.getTime() - (totalRounds - 1 - i) * 35 * 86400000);
      const dateLabel = `${d.getFullYear()}.${pad2(d.getMonth() + 1)}.${pad2(d.getDate())}`;
      let price = appPrice;
      if (isLast) {
        price = minPrice;
      } else if (i > 0 && appPrice > 0) {
        const ratio = Math.pow(minPrice / appPrice, i / failCount);
        price = Math.round((appPrice * ratio) / 100000) * 100000;
      }
      const pct = appPrice > 0 ? Math.round((price / appPrice) * 100) : 100;
      const label = isLast ? (prop.status || (failCount === 0 ? '신건' : '진행')) : '유찰';
      rounds.push({ roundNum, dateLabel, price, pct, label, isCurrent: isLast });
    }
    return rounds;
  }

  function buildPriceComparisonSvg(prop) {
    const appPrice = Math.max(10000000, Number(prop.appraisal_price || 100000000));
    const minPrice = Math.max(5000000, Number(prop.min_price || appPrice * 0.7));
    const seed = Number(prop.id || 1);
    const multipliers = [0.94, 1.02, 0.98, 1.06, 1.01].map((m, idx) => m + (((seed + idx) % 5) - 2) * 0.015);
    const labels = ['6개월 전', '4개월 전', '2개월 전', '최근 시세', '인근 호가'];
    const points = multipliers.map((m, idx) => ({
      label: labels[idx],
      val: Math.round((appPrice * m) / 1000000) * 1000000,
    }));

    const allVals = [...points.map((p) => p.val), minPrice, appPrice];
    const maxV = Math.max(...allVals) * 1.12;
    const minV = Math.min(...allVals) * 0.82;
    const span = Math.max(1, maxV - minV);

    const W = 620;
    const H = 210;
    const padL = 70;
    const padR = 24;
    const padT = 22;
    const padB = 34;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const toY = (v) => padT + plotH - ((v - minV) / span) * plotH;
    const toX = (i) => padL + (i / (points.length - 1)) * plotW;

    const minY = toY(minPrice);
    const appY = toY(appPrice);
    const polyPts = points.map((p, i) => `${toX(i).toFixed(1)},${toY(p.val).toFixed(1)}`).join(' ');

    const gridTicks = [minV + span * 0.15, minV + span * 0.5, minV + span * 0.85];

    return `
      <svg class="price-chart-svg" viewBox="0 0 ${W} ${H}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="최저가 대 인근 참고 시세 비교 차트">
        <rect x="0" y="0" width="${W}" height="${H}" fill="#ffffff" rx="6"/>
        ${gridTicks.map((v) => {
          const y = toY(v).toFixed(1);
          return `
            <line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="#e2e8f0" stroke-width="1"/>
            <text x="${padL - 8}" y="${Number(y) + 4}" text-anchor="end" font-size="10.5" fill="#64748b">${escapeHtml(formatKRWShort(v))}</text>
          `;
        }).join('')}

        <!-- Appraisal reference line -->
        <line x1="${padL}" y1="${appY.toFixed(1)}" x2="${W - padR}" y2="${appY.toFixed(1)}" stroke="#94a3b8" stroke-width="1.2" stroke-dasharray="3 3"/>
        <text x="${W - padR - 4}" y="${(appY - 5).toFixed(1)}" text-anchor="end" font-size="10" font-weight="700" fill="#64748b">감정가 ${escapeHtml(formatKRWShort(appPrice))}</text>

        <!-- Subject Min Price reference line -->
        <line x1="${padL}" y1="${minY.toFixed(1)}" x2="${W - padR}" y2="${minY.toFixed(1)}" stroke="#2563eb" stroke-width="2" stroke-dasharray="6 4"/>
        <rect x="${padL + 4}" y="${(minY - 18).toFixed(1)}" width="142" height="16" rx="4" fill="#eff6ff" stroke="#bfdbfe"/>
        <text x="${padL + 10}" y="${(minY - 6).toFixed(1)}" font-size="10.5" font-weight="800" fill="#1d4ed8">본건 최저가 ${escapeHtml(formatKRWShort(minPrice))}</text>

        <!-- Nearby reference polyline -->
        <polyline fill="none" stroke="#10b981" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round" points="${polyPts}"/>

        ${points.map((p, i) => {
          const cx = toX(i).toFixed(1);
          const cy = toY(p.val).toFixed(1);
          return `
            <circle cx="${cx}" cy="${cy}" r="4.5" fill="#ffffff" stroke="#059669" stroke-width="2.4">
              <title>${escapeHtml(p.label)}: ${escapeHtml(formatKRW(p.val))}</title>
            </circle>
            <text x="${cx}" y="${Number(cy) - 9}" text-anchor="middle" font-size="10" font-weight="700" fill="#047857">${escapeHtml(formatKRWShort(p.val))}</text>
            <text x="${cx}" y="${H - 12}" text-anchor="middle" font-size="10.5" fill="#475569">${escapeHtml(p.label)}</text>
          `;
        }).join('')}
      </svg>
    `;
  }

  function buildNearbyComparisonRows(prop) {
    const appPrice = Number(prop.appraisal_price || 100000000);
    const minPrice = Number(prop.min_price || appPrice);
    const baseM2 = Number(prop.building_area_m2 || 0) > 0 ? Number(prop.building_area_m2) : Math.max(33, Number(prop.land_area_m2 || 84));
    const regionBase = (prop.address || prop.region || '인근 지역').split(' ').slice(0, 2).join(' ');
    const pType = prop.property_type || '유사물건';

    const rows = [
      {
        isSubject: true,
        label: '본건 (경공매 최저가)',
        loc: `${regionBase} · ${prop.case_number || ''}`,
        areaM2: baseM2,
        price: minPrice,
        gapText: '기준가',
      },
      {
        isSubject: false,
        label: '인근 참고 시세 ①',
        loc: `${regionBase} 인근 ${pType} (최근 실거래 추정)`,
        areaM2: Math.round(baseM2 * 0.96 * 10) / 10,
        price: Math.round((appPrice * 0.98) / 1000000) * 1000000,
      },
      {
        isSubject: false,
        label: '인근 참고 시세 ②',
        loc: `${regionBase} 반경 1km ${pType} (호가 평균)`,
        areaM2: Math.round(baseM2 * 1.05 * 10) / 10,
        price: Math.round((appPrice * 1.06) / 1000000) * 1000000,
      },
      {
        isSubject: false,
        label: '인근 참고 시세 ③',
        loc: `${regionBase} 유사 입지 낙찰 참고`,
        areaM2: Math.round(baseM2 * 1.01 * 10) / 10,
        price: Math.round((appPrice * 0.92) / 1000000) * 1000000,
      },
    ];

    return rows.map((r) => {
      if (!r.isSubject) {
        const diff = r.price - minPrice;
        r.gapText = diff >= 0 ? `+${formatKRWShort(diff)} 높음` : `${formatKRWShort(Math.abs(diff))} 낮음`;
      }
      return r;
    });
  }

  function renderSignalGaugeSvg(grade, score) {
    const color = grade === 'A' ? '#059669' : (grade === 'B' ? '#d97706' : '#e11d48');
    const r = 28;
    const circ = 2 * Math.PI * r;
    const dash = (Math.max(0, Math.min(100, score)) / 100) * circ;
    return `
      <svg width="72" height="72" viewBox="0 0 72 72" aria-hidden="true">
        <circle cx="36" cy="36" r="${r}" fill="none" stroke="#e2e8f0" stroke-width="7"/>
        <circle cx="36" cy="36" r="${r}" fill="none" stroke="${color}" stroke-width="7"
          stroke-dasharray="${dash.toFixed(1)} ${circ.toFixed(1)}" stroke-linecap="round"
          transform="rotate(-90 36 36)"/>
        <text x="36" y="34" text-anchor="middle" font-size="14" font-weight="800" fill="${color}">${escapeHtml(grade)}등급</text>
        <text x="36" y="48" text-anchor="middle" font-size="10.5" font-weight="700" fill="#475569">${score}점</text>
      </svg>
    `;
  }

  function renderDetailMiniMap(prop) {
    destroyDetailMiniMap();
    const container = document.getElementById('detailMiniMapContainer');
    if (!container) return;

    const rawLat = Number(prop && prop.lat);
    const rawLng = Number(prop && prop.lng);
    const coordVerified = prop && prop.coord_verified !== undefined ? Number(prop.coord_verified) : 1;
    const hasVerifiedCoord = coordVerified !== 0 && Number.isFinite(rawLat) && Number.isFinite(rawLng) && rawLat > 30 && rawLng > 120;

    if (!hasVerifiedCoord) {
      container.innerHTML = `
        <div style="display:flex;flex-direction:column;align-items:center;justify-content:center;height:100%;min-height:140px;background:#f8fafc;border:1px dashed #cbd5e1;border-radius:8px;padding:14px;text-align:center;color:#475569;">
          <div style="font-size:13px;font-weight:700;color:#0f172a;margin-bottom:4px;">위치 좌표 미확인</div>
          <div style="font-size:11.5px;color:#64748b;line-height:1.4;">정확한 지번 좌표를 찾지 못해 시청·구청 임의 핀을 표시하지 않았습니다.<br/>아래 네이버·다음(카카오)·디스코 링크로 직접 확인하세요.</div>
        </div>
      `;
      return;
    }

    const [lat, lng] = [rawLat, rawLng];
    if (window.L) {
      try {
        const miniMap = window.L.map(container, {
          center: [lat, lng],
          zoom: 16,
          zoomControl: false,
          attributionControl: false,
          dragging: true,
          scrollWheelZoom: false,
        });
        const layers = addKoreanBaseTileLayer(miniMap, { showCadastralWms: false });

        const typeInfo = getConcretePropertyType(prop);
        const colorCls = getPinColorClass(typeInfo.label || prop.property_type);
        const icon = window.L.divIcon({
          className: 'madang-pin-wrapper',
          html: `<div class="madang-pin ${colorCls}" style="min-width:74px;">
            <div class="pin-head"><span>${escapeHtml(typeInfo.label || prop.property_type || '물건')}</span></div>
            <div class="pin-body"><div class="pin-price">${escapeHtml(formatKRWShort(prop.min_price))}</div></div>
          </div>`,
          iconSize: [80, 44],
          iconAnchor: [40, 44],
        });
        window.L.marker([lat, lng], { icon }).addTo(miniMap);
        state.detailMiniMap = miniMap;
        if (window.MissgoMapExt && typeof window.MissgoMapExt.attachToMap === 'function') {
          const pnuVal = String(prop.pnu || (prop.portal_links && prop.portal_links.pnu) || '').trim();
          state.missgoMiniMap = window.MissgoMapExt.attachToMap(miniMap, {
            mode: 'mini',
            container: container,
            headerControlsEl: document.getElementById('detailMiniMapHeaderControls'),
            vworldKey: state.vworldKey || '',
            baseLayer: layers.baseLayer,
            satLayer: layers.satLayer,
            lat: lat,
            lng: lng,
            pnu: pnuVal,
            propId: prop.id,
            toast: showToast,
          });
        }
        setTimeout(() => miniMap.invalidateSize(), 60);
        return;
      } catch {
        // Fallback to offline SVG mini map
      }
    }

    // Offline SVG mini map card
    container.innerHTML = `
      <svg viewBox="0 0 260 140" width="100%" height="100%" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="오프라인 위치 미니맵">
        <rect width="260" height="140" fill="#e8f2fc"/>
        <g stroke="#cbd5e1" stroke-width="0.8">
          <line x1="0" y1="35" x2="260" y2="35"/><line x1="0" y1="70" x2="260" y2="70"/><line x1="0" y1="105" x2="260" y2="105"/>
          <line x1="65" y1="0" x2="65" y2="140"/><line x1="130" y1="0" x2="130" y2="140"/><line x1="195" y1="0" x2="195" y2="140"/>
        </g>
        <path d="M10 112 Q85 88 145 72 T250 38" fill="none" stroke="#93c5fd" stroke-width="6" stroke-linecap="round" opacity="0.6"/>
        <circle cx="130" cy="68" r="18" fill="#2563eb" opacity="0.14"/>
        <path d="M130 42 C119 42 111 50 111 61 C111 75 130 92 130 92 C130 92 149 75 149 61 C149 50 141 42 130 42 Z" fill="#2563eb"/>
        <circle cx="130" cy="60" r="6" fill="#ffffff"/>
        <rect x="64" y="106" width="132" height="22" rx="11" fill="#ffffff" stroke="#bfdbfe"/>
        <text x="130" y="121" text-anchor="middle" font-size="10.5" font-weight="700" fill="#1e3a8a">${lat.toFixed(4)}, ${lng.toFixed(4)}</text>
      </svg>
    `;
  }

  function renderSidebarFavMenus(prop) {
    const starred = getStarredMenus();
    const encCase = encodeURIComponent(prop.case_number || '');
    const links = getExternalPortalLinks(prop);
    const photoCount = getPropertyPhotos(prop).length;
    const isOnbidMenu = (prop.source || '').includes('온비드');
    const isBankruptcyMenu = (prop.source || '').includes('파산') || String(prop.case_number || '').includes('파산');
    const docIdMap = {
      '매각물건명세서': 'doc-spec',
      '재산명세서': 'doc-spec',
      '감정평가서': 'doc-appraisal',
      '현황조사서': 'doc-status',
      '공매공고문': 'doc-notice',
      '공고문&첨부파일': 'doc-notice',
      '등기부등본': 'doc-registry',
      '건축물대장': 'doc-building',
    };
    const docListForSource = isOnbidMenu
      ? ['재산명세서', '감정평가서', '공매공고문', '등기부등본', '건축물대장']
      : REPORT_DOC_TYPES;

    const groups = [
      {
        title: '물건',
        items: [
          { id: 'obj-info', label: '물건정보', action: 'scroll', target: 'sec-basic' },
          { id: 'obj-photo', label: '사진보기', action: 'open-lightbox', badge: photoCount, badgeClass: 'photo-badge' },
          { id: 'obj-nearby', label: '인근진행물건', action: 'open-report-map' },
          { id: 'obj-map', label: '지도보기', action: 'show-map' },
          { id: 'obj-kakao-rv', label: '카카오 로드뷰', link: links.kakaoRoadview },
          { id: 'obj-kakao-map', label: '카카오지도', link: links.kakaoMap },
          { id: 'obj-naver-map', label: '네이버지도', link: links.naverMap },
        ],
      },
      {
        title: '문서',
        items: [
          ...docListForSource.map((dt) => {
            const matchedDocs = dt === '공매공고문'
              ? [...getDocsByType(prop, '공매공고문'), ...getDocsByType(prop, '공고문&첨부파일')]
              : (dt === '재산명세서'
                ? [...getDocsByType(prop, '재산명세서'), ...getDocsByType(prop, '공매재산명세서')]
                : getDocsByType(prop, dt));
            return {
              id: docIdMap[dt] || `doc-${dt}`,
              label: dt === '재산명세서' ? '재산명세서(공매)' : dt,
              action: 'open-report-doc',
              docType: dt === '공매공고문' ? '공고문&첨부파일' : dt,
              badge: matchedDocs.length,
            };
          }),
          isOnbidMenu
            ? { id: 'doc-onbid', label: '온비드 공매정보', href: 'https://www.onbid.co.kr' }
            : (isBankruptcyMenu
              ? { id: 'doc-bankruptcy', label: '대법원 파산공고', href: 'https://www.scourt.go.kr' }
              : { id: 'doc-court', label: '대법원 경매정보', href: 'https://www.courtauction.go.kr' }),
          { id: 'doc-iros', label: '인터넷등기소', href: 'http://www.iros.go.kr' },
          { id: 'doc-eais', label: '건축물대장 세움터', href: 'https://www.eais.go.kr' },
        ],
      },
      {
        title: '분석',
        items: [
          { id: 'ana-signal', label: '공략 시그널', action: 'scroll', target: 'sec-signal' },
          { id: 'ana-law', label: '대법원 판례(OPEN LAW)', href: `https://www.law.go.kr/precSc.do?query=${encCase || encodeURIComponent('경매')}` },
          { id: 'ana-gpt', label: 'ChatGPT 분석 프롬프트 복사', action: 'copy-gpt', isAi: true },
          { id: 'ana-claude', label: 'Claude 분석 프롬프트 복사', action: 'copy-claude', isAi: true },
        ],
      },
      {
        title: '사이트',
        items: [
          { id: 'site-disco', label: '디스코(DISCO)', link: links.disco },
          { id: 'site-eum', label: '토지이음', link: links.eum },
          { id: 'site-molit', label: '국토부 실거래가', link: links.molit },
          { id: 'site-onbid', label: '온비드', link: links.onbid },
          { id: 'site-naverland', label: '네이버 부동산', link: links.naverLand },
          { id: 'site-asil', label: '아실', link: links.asil },
          { id: 'site-hogang', label: '호갱노노', link: links.hogangnono },
          { id: 'site-bdsplanet', label: '부동산플래닛', link: links.bdsplanet },
        ],
      },
    ];

    const allItems = groups.flatMap((g) => g.items);
    const starredItems = allItems.filter((it) => starred.has(it.id));

    const renderRow = (item) => {
      const isStarred = starred.has(item.id);
      const cls = `fav-menu-action${item.isAi ? ' ai-prompt-btn' : ''}`;
      const badgeHtml = item.badge > 0
        ? `<span class="doc-count-badge ${escapeHtml(item.badgeClass || '')}">${item.badge}</span>`
        : '';
      let mainEl = '';
      if (item.link) {
        const directTag = item.link.isDirect ? '<span class="direct-link-tag">직결</span>' : '';
        mainEl = `<a class="${cls}" ${buildSmartLinkAttrs(item.link)}><span>${escapeHtml(item.label)}${directTag}</span> ↗</a>`;
      } else if (item.href) {
        mainEl = `<a class="${cls}" href="${escapeHtml(item.href)}" target="_blank" rel="noopener noreferrer">${escapeHtml(item.label)} ↗</a>`;
      } else {
        const docAttr = item.docType ? ` data-doc-type="${escapeHtml(item.docType)}"` : '';
        mainEl = `<button type="button" class="${cls}" data-menu-action="${escapeHtml(item.action)}" data-menu-target="${escapeHtml(item.target || '')}"${docAttr}>${escapeHtml(item.label)}${badgeHtml}</button>`;
      }
      return `
        <div class="fav-menu-row">
          ${mainEl}
          <button type="button" class="star-toggle-btn ${isStarred ? 'starred' : ''}" data-star-id="${escapeHtml(item.id)}" aria-label="즐겨찾기 토글" title="${isStarred ? '즐겨찾기 해제' : '즐겨찾기 추가'}">${isStarred ? '★' : '☆'}</button>
        </div>
      `;
    };

    return `
      <div class="sidebar-card favorite-menu-card" id="sidebarFavMenuCard">
        <div class="fav-menu-header">
          <span>즐겨찾는 메뉴</span>
          <span style="font-size:11px; color:var(--text-muted); font-weight:600;">★ ${starredItems.length}</span>
        </div>
        ${starredItems.length ? `
          <div class="fav-menu-group">
            <div class="fav-group-title">⭐ 나의 즐겨찾기</div>
            ${starredItems.map(renderRow).join('')}
          </div>
        ` : ''}
        ${groups.map((g) => `
          <div class="fav-menu-group">
            <div class="fav-group-title">${escapeHtml(g.title)}</div>
            ${g.items.map(renderRow).join('')}
          </div>
        `).join('')}
      </div>
    `;
  }

  function cleanOccupancyNoteText(raw) {
    const s = String(raw || '').replace(/\s+/g, ' ').trim();
    if (!s || /^번호\s+소재지\s+임대차관계/.test(s)) {
      return '현황조사서상 등록 임차내역 미기재 (현장 점유·임대차 직접 확인 필요)';
    }
    return s;
  }

  function renderRichMarkdown(rawText) {
    const safe = escapeHtml(String(rawText || '').trim());
    if (!safe) return '';
    const lines = safe.split(/\r?\n/);
    const out = [];
    let inList = false;
    const fmtInline = (s) => s
      .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/\*([^*\n]+)\*/g, '<em>$1</em>')
      .replace(/`([^`]+)`/g, '<code>$1</code>');

    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line) {
        if (inList) { out.push('</ul>'); inList = false; }
        continue;
      }
      if (/^---+$/.test(line)) {
        if (inList) { out.push('</ul>'); inList = false; }
        out.push('<hr class="ai-md-hr" />');
        continue;
      }
      const hMatch = line.match(/^#{1,4}\s+(.+)$/);
      if (hMatch) {
        if (inList) { out.push('</ul>'); inList = false; }
        out.push(`<h4 class="ai-md-h">${fmtInline(hMatch[1])}</h4>`);
        continue;
      }
      const numHead = line.match(/^(\d+\.\s*\[[^\]]+\].*)$/);
      if (numHead) {
        if (inList) { out.push('</ul>'); inList = false; }
        out.push(`<h4 class="ai-md-h">${fmtInline(numHead[1])}</h4>`);
        continue;
      }
      const liMatch = line.match(/^[-*•]\s+(.+)$/) || line.match(/^\d+\.\s+(.+)$/);
      if (liMatch) {
        if (!inList) { out.push('<ul class="ai-md-ul">'); inList = true; }
        out.push(`<li>${fmtInline(liMatch[1])}</li>`);
        continue;
      }
      if (inList) { out.push('</ul>'); inList = false; }
      out.push(`<p class="ai-md-p">${fmtInline(line)}</p>`);
    }
    if (inList) out.push('</ul>');
    return out.join('\n');
  }

  function renderDetailParcelIntelCard(intel, prop) {
    const slot = document.getElementById('detailParcelIntelCard');
    if (!slot) return;
    if (!intel || intel.ok === false) {
      const errMsg = intel && (intel.error || intel.reason || intel.message);
      if (errMsg) {
        slot.innerHTML = `
          <div class="parcel-intel-card">
            <div class="parcel-intel-head">
              <span class="parcel-intel-title">🛣 인접도로 국유지/사유지 · 소유구분 · 적용법률</span>
              <span style="font-size:11.5px;color:#64748b;">조회 대기</span>
            </div>
            <div style="font-size:12.2px;color:#64748b;">${escapeHtml(errMsg)}</div>
          </div>
        `;
      } else {
        slot.innerHTML = '';
      }
      return;
    }

    const ownerType = String(intel.posesnSeCodeNm || intel.owner_type || (intel.subject && intel.subject.owner_type) || '미확인').trim();
    const rawCo = intel.cnrsPsnCo ?? intel.co_owner_count ?? intel.share_count ?? (intel.subject && intel.subject.co_owner_count) ?? 0;
    const coOwners = Number(rawCo) || 0;
    const isCoOwned = Boolean(intel.is_co_owned) || coOwners >= 2;
    const jimok = String(intel.lndcgrCodeNm || intel.jimok || (prop && prop.jimok) || '-').trim();
    const zoning = String(intel.prpos_area_1 || intel.prpos_area || intel.zoning || '-').trim();

    const adjRoads = Array.isArray(intel.adjacent_roads) ? intel.adjacent_roads : (Array.isArray(intel.adjacent_parcels) ? intel.adjacent_parcels : []);
    const pubRoads = adjRoads.filter((r) => (r.is_road_jimok || r.is_road || String(r.jimok || '').includes('도로')) && (r.is_public || r.is_public_owner));
    const privRoads = adjRoads.filter((r) => (r.is_road_jimok || r.is_road || String(r.jimok || '').includes('도로')) && !(r.is_public || r.is_public_owner));
    const pubCount = Number(intel.public_road_count ?? pubRoads.length);
    const privCount = Number(intel.private_road_count ?? privRoads.length);
    const verdict = String(intel.road_ownership_verdict || intel.verdict || '').toLowerCase();

    let cardStateCls = '';
    let verdictBadgeHtml = '<span style="background:#475569;color:#fff;padding:3px 10px;border-radius:999px;font-size:11.5px;font-weight:800;">도로 소유주체 확인 필요</span>';
    if (verdict === 'public_ok' || pubCount > 0) {
      cardStateCls = 'is-safe';
      verdictBadgeHtml = '<span style="background:#16a34a;color:#fff;padding:3px 10px;border-radius:999px;font-size:11.5px;font-weight:800;">국유지/공유지 공도 확인 ✅</span>';
    } else if (verdict === 'private_risk' || verdict === 'no_road_parcel' || privCount > 0) {
      cardStateCls = 'is-danger';
      verdictBadgeHtml = '<span style="background:#dc2626;color:#fff;padding:3px 10px;border-radius:999px;font-size:11.5px;font-weight:800;">사유지 도로·맹지 위험 🚨</span>';
    } else if (isCoOwned) {
      cardStateCls = 'is-warn';
    }

    const urbanRoads = Array.isArray(intel.urban_plan_roads) ? intel.urban_plan_roads : [];
    const urbanOverlap = Boolean(intel.urban_road_overlaps) || urbanRoads.some((u) => u && u.overlaps_subject);
    let urbanRoadHtml = '<span style="color:#64748b;font-weight:600;">저촉·인접 도시계획도로 미확인</span>';
    if (urbanRoads.length > 0) {
      const roadNames = urbanRoads.slice(0, 3).map((u) => (typeof u === 'string' ? u : (u.name || '도시계획도로'))).join(', ');
      urbanRoadHtml = urbanOverlap
        ? `<span style="color:#b91c1c;font-weight:800;">⚠️ 도시계획도로 본건 저촉 포착 (${escapeHtml(roadNames)})</span>`
        : `<span style="color:#0369a1;font-weight:800;">🛣 인근 도시계획도로 ${urbanRoads.length}건 인접 (${escapeHtml(roadNames)})</span>`;
    }

    const roadChipsHtml = adjRoads.slice(0, 8).map((r) => {
      const isPub = Boolean(r.is_public || r.is_public_owner);
      const jb = r.jibun || r.addr || '-';
      const jm = r.jimok || r.lndcgrCodeNm || '';
      const ow = r.posesnSeCodeNm || r.owner_type || '미확인';
      return `<span class="parcel-road-chip ${isPub ? 'is-pub' : 'is-priv'}" title="${escapeHtml(r.note || '')}">${isPub ? '✅' : '🚨'} ${escapeHtml(jb)} (${escapeHtml(jm || '필지')} · ${escapeHtml(ow)})</span>`;
    }).join('');

    const laws = Array.isArray(intel.applicable_laws) ? intel.applicable_laws : [];
    const propPrecs = (prop && Array.isArray(prop.precedents)) ? prop.precedents : [];
    const lawLinksHtml = laws.map((lw) => {
      const title = typeof lw === 'string' ? lw : `${lw.law || lw.name || '관련법령'}${lw.article ? ' ' + lw.article : ''}`;
      const href = (typeof lw === 'object' && (lw.law_url || lw.url))
        ? (lw.law_url || lw.url)
        : `https://www.law.go.kr/lsSc.do?query=${encodeURIComponent(title)}`;
      const reason = (typeof lw === 'object' && (lw.reason || lw.summary)) ? (lw.reason || lw.summary) : '';
      return `<a class="parcel-law-link" href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer" title="${escapeHtml(reason)}">⚖️ ${escapeHtml(title)} ↗</a>`;
    }).join('');
    const precLinksHtml = propPrecs.slice(0, 3).map((pc) => {
      const lbl = pc.case_no || pc.title || '관련 판례';
      const href = pc.url || `https://www.law.go.kr/precSc.do?query=${encodeURIComponent(lbl)}`;
      return `<a class="parcel-law-link" href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer" title="${escapeHtml(pc.point || pc.title || '')}">📜 ${escapeHtml(lbl)} ↗</a>`;
    }).join('');

    slot.innerHTML = `
      <div class="parcel-intel-card ${cardStateCls}">
        <div class="parcel-intel-head">
          <span class="parcel-intel-title">🛣 인접도로 국유지/사유지 · 소유구분 · 적용법률</span>
          ${verdictBadgeHtml}
        </div>

        <div class="parcel-intel-grid">
          <div class="parcel-intel-kv">
            <span class="parcel-intel-k">본건 소유구분</span>
            <span class="parcel-intel-v">${escapeHtml(ownerType)}</span>
          </div>
          <div class="parcel-intel-kv ${isCoOwned ? 'is-alert' : ''}">
            <span class="parcel-intel-k">공유인수</span>
            <span class="parcel-intel-v ${isCoOwned ? 'is-danger' : ''}">
              ${coOwners >= 2 ? `🔴 공유 ${coOwners}명 (지분·공유 주의!)` : (coOwners === 1 ? '단독 (1명)' : '미조회')}
            </span>
          </div>
          <div class="parcel-intel-kv">
            <span class="parcel-intel-k">공식 지목</span>
            <span class="parcel-intel-v">${escapeHtml(jimok || '-')}</span>
          </div>
          <div class="parcel-intel-kv">
            <span class="parcel-intel-k">용도지역</span>
            <span class="parcel-intel-v">${escapeHtml(zoning || '-')}</span>
          </div>
        </div>

        ${isCoOwned && intel.co_ownership_warning ? `
          <div style="margin-bottom:8px;padding:7px 10px;border-radius:8px;background:#fef2f2;border:1px solid #fca5a5;color:#991b1b;font-size:12px;font-weight:700;">
            🚨 ${escapeHtml(intel.co_ownership_warning)}
          </div>
        ` : ''}

        ${intel.road_ownership_summary ? `
          <div style="font-size:12.4px;line-height:1.55;color:#0f172a;margin-bottom:6px;">
            <strong>인접 도로 소유주체 판정:</strong> ${escapeHtml(intel.road_ownership_summary)}
          </div>
        ` : ''}

        ${roadChipsHtml ? `<div class="parcel-intel-roads-row">${roadChipsHtml}</div>` : ''}

        <div style="font-size:12px;margin-top:6px;padding:6px 10px;border-radius:7px;background:#f8fafc;border:1px solid #e2e8f0;">
          <strong>도시계획도로:</strong> ${urbanRoadHtml}
        </div>

        ${Array.isArray(intel.usage_matrix) && intel.usage_matrix.length ? `
          <div class="usage-matrix-wrap">
            <div class="usage-matrix-title">🚦 이 땅의 업종별 허가 가능 신호등 · 핵심 허가조건</div>
            <div class="usage-matrix-grid">
              ${intel.usage_matrix.map((u) => {
                const cls = u.status === '가능' ? 'is-ok' : (u.status === '조건부' ? 'is-cond' : 'is-no');
                const icon = u.status === '가능' ? '🟢' : (u.status === '조건부' ? '🟡' : '🔴');
                return `
                  <div class="usage-matrix-card ${cls}">
                    <div class="usage-matrix-head">
                      <span class="usage-name">${escapeHtml(u.name || '')}</span>
                      <span class="usage-pill ${cls}">${icon} ${escapeHtml(u.status || '')}</span>
                    </div>
                    <div class="usage-reason">${escapeHtml(u.reason || '')}</div>
                    <div class="usage-cond">조건: ${escapeHtml(u.key_condition || '')}</div>
                  </div>
                `;
              }).join('')}
            </div>
          </div>
        ` : ''}

        ${(lawLinksHtml || precLinksHtml) ? `
          <div class="parcel-laws-wrap">
            <div class="parcel-laws-title">적용 법률 · 판례 1클릭 원문 조회 (법제처 국가법령정보센터)</div>
            <div class="parcel-law-chips">${lawLinksHtml}${precLinksHtml}</div>
          </div>
        ` : ''}
      </div>
    `;
  }

  function renderRoadLegalAuditCard(audit) {
    const slot = document.getElementById('roadLegalAuditSlot');
    if (!slot || !audit || !audit.ok) return;

    const lvl = audit.verdict_level || 'info';
    const bgMap = {
      danger: { bg: '#fef2f2', border: '#fca5a5', title: '#991b1b', badgeBg: '#dc2626', badgeFg: '#fff', icon: '🚨' },
      warn: { bg: '#fffbeb', border: '#fcd34d', title: '#92400e', badgeBg: '#d97706', badgeFg: '#fff', icon: '⚠️' },
      safe: { bg: '#ecfdf5', border: '#6ee7b7', title: '#065f46', badgeBg: '#059669', badgeFg: '#fff', icon: '✅' },
      info: { bg: '#f8fafc', border: '#cbd5e1', title: '#1e293b', badgeBg: '#475569', badgeFg: '#fff', icon: 'ℹ️' },
    };
    const st = bgMap[lvl] || bgMap.info;
    const lc = audit.subject_land_char || {};
    const pos = audit.subject_possession || {};
    const lu = Array.isArray(audit.subject_land_use) ? audit.subject_land_use : [];
    const warns = Array.isArray(audit.warnings) ? audit.warnings : [];
    const neighbors = Array.isArray(audit.adjacent_parcels) ? audit.adjacent_parcels : [];

    const pastBlindHtml = (Array.isArray(lc.past_blind_years) && lc.past_blind_years.length)
      ? `<span style="background:#fee2e2;color:#991b1b;padding:2px 7px;border-radius:6px;font-weight:700;">과거 맹지 이력(${escapeHtml(lc.past_blind_years.slice(0, 3).join(', '))}년)</span>`
      : '';

    const rowsHtml = neighbors.slice(0, 10).map((nb) => {
      let badge = '<span style="color:#64748b;">인접필지</span>';
      if (nb.is_road_jimok && nb.is_public_owner) {
        badge = '<span style="background:#d1fae5;color:#065f46;padding:1px 6px;border-radius:4px;font-weight:700;">국·공유 공도</span>';
      } else if (nb.is_road_jimok) {
        badge = '<span style="background:#fef3c7;color:#92400e;padding:1px 6px;border-radius:4px;font-weight:700;">사유지 도로</span>';
      } else if (nb.is_road_strip_candidate) {
        badge = `<span style="background:#fee2e2;color:#b91c1c;padding:1px 6px;border-radius:4px;font-weight:700;">⚠ 도로형태 사유지 (폭 약 ${escapeHtml(String(nb.width_m || '-'))}m)</span>`;
      }
      return `
        <tr>
          <td style="padding:5px 8px;border-bottom:1px solid #e2e8f0;font-weight:700;">${escapeHtml(nb.jibun || '-')}</td>
          <td style="padding:5px 8px;border-bottom:1px solid #e2e8f0;">${escapeHtml(nb.jimok || '-')}</td>
          <td style="padding:5px 8px;border-bottom:1px solid #e2e8f0;font-weight:700;color:${nb.is_public_owner ? '#047857' : '#b91c1c'};">${escapeHtml(nb.owner_type || '미확인')}</td>
          <td style="padding:5px 8px;border-bottom:1px solid #e2e8f0;">${nb.official_price_m2 ? `${Number(nb.official_price_m2).toLocaleString('ko-KR')}원/㎡` : '-'}</td>
          <td style="padding:5px 8px;border-bottom:1px solid #e2e8f0;">${badge}</td>
        </tr>
      `;
    }).join('');

    slot.innerHTML = `
      <div style="background:${st.bg};border:1.5px solid ${st.border};border-radius:12px;padding:14px 16px;margin-bottom:16px;">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:8px;">
          <strong style="color:${st.title};font-size:14px;">${st.icon} VWorld 연속지적도·인접필지 도로 소유구분 실조회</strong>
          <span style="background:${st.badgeBg};color:${st.badgeFg};font-size:11.5px;font-weight:700;padding:3px 10px;border-radius:999px;">${escapeHtml(audit.verdict_label || '')}</span>
        </div>
        <p style="margin:0 0 10px 0;font-size:12.8px;line-height:1.6;color:#0f172a;">${escapeHtml(audit.summary || '')}</p>
        <div style="display:flex;flex-wrap:wrap;gap:6px;font-size:11.8px;margin-bottom:10px;color:#334155;">
          <span style="background:#fff;border:1px solid #cbd5e1;padding:2px 8px;border-radius:6px;">본건 지목: <strong>${escapeHtml(lc.jimok || '-')}</strong></span>
          <span style="background:#fff;border:1px solid #cbd5e1;padding:2px 8px;border-radius:6px;">용도지역: <strong>${escapeHtml(lc.prpos_area || '-')}</strong></span>
          <span style="background:#fff;border:1px solid #cbd5e1;padding:2px 8px;border-radius:6px;">공부 접면: <strong>${escapeHtml(lc.road_side || '-')}</strong></span>
          <span style="background:#fff;border:1px solid #cbd5e1;padding:2px 8px;border-radius:6px;">지형: <strong>${escapeHtml(lc.terrain_height || '-')} · ${escapeHtml(lc.terrain_shape || '-')}</strong></span>
          <span style="background:#fff;border:1px solid #cbd5e1;padding:2px 8px;border-radius:6px;">본건 소유: <strong>${escapeHtml(pos.owner_type || '-')}</strong></span>
          <span style="background:#fff;border:1px solid #cbd5e1;padding:2px 8px;border-radius:6px;">인접 국·공유 공도: <strong style="color:${audit.public_road_count > 0 ? '#047857' : '#dc2626'};">${Number(audit.public_road_count || 0)}필지</strong></span>
          ${pastBlindHtml}
        </div>
        ${lu.length ? `<div style="font-size:11.5px;color:#475569;margin-bottom:8px;"><strong>토지이용계획:</strong> ${escapeHtml(lu.slice(0, 6).join(' · '))}</div>` : ''}
        ${warns.length ? `
          <ul style="margin:0 0 10px 0;padding-left:18px;font-size:12.2px;color:${st.title};line-height:1.55;">
            ${warns.map((w) => `<li>${escapeHtml(w)}</li>`).join('')}
          </ul>
        ` : ''}
        ${neighbors.length ? `
          <details ${lvl === 'danger' || lvl === 'warn' ? 'open' : ''} style="background:#fff;border:1px solid #e2e8f0;border-radius:8px;padding:8px 10px;">
            <summary style="cursor:pointer;font-size:12px;font-weight:700;color:#1e293b;">직접 맞닿은 인접 필지 실조회 결과 (${neighbors.length}필지 — VWorld 공식 토지소유정보)</summary>
            <div style="overflow-x:auto;margin-top:8px;">
              <table style="width:100%;border-collapse:collapse;font-size:11.8px;">
                <thead>
                  <tr style="background:#f8fafc;color:#475569;text-align:left;">
                    <th style="padding:5px 8px;border-bottom:1px solid #cbd5e1;">지번</th>
                    <th style="padding:5px 8px;border-bottom:1px solid #cbd5e1;">지목</th>
                    <th style="padding:5px 8px;border-bottom:1px solid #cbd5e1;">소유구분</th>
                    <th style="padding:5px 8px;border-bottom:1px solid #cbd5e1;">공시지가</th>
                    <th style="padding:5px 8px;border-bottom:1px solid #cbd5e1;">도로 법적 판별</th>
                  </tr>
                </thead>
                <tbody>${rowsHtml}</tbody>
              </table>
            </div>
          </details>
        ` : ''}
      </div>
    `;
  }

  function renderPropertyDetail(prop) {
    if (!prop) return;
    state.currentDetail = prop;
    window.openPropertyDetailById = selectProperty;

    const grade = prop.signal_grade || '미분석';
    const gradeKey = grade === '미분석' ? 'U' : grade;
    const score = Math.max(0, Math.min(100, Number(prop.signal_score ?? 0)));
    const gradeBadgeText = grade === '미분석' ? '미분석 (서류 필요)' : `${grade}등급 · ${score}점`;
    const rate = calcMinRate(prop.min_price, prop.appraisal_price);
    const failCount = Number(prop.fail_count ?? 0);
    const rights = Array.isArray(prop.special_rights) ? prop.special_rights : [];
    const attrTags = Array.isArray(prop.attribute_tags) ? prop.attribute_tags : [];
    const reasons = Array.isArray(prop.signal_reasons) ? prop.signal_reasons : [];
    const precedents = Array.isArray(prop.precedents) ? prop.precedents : [];
    const checklist = Array.isArray(prop.checklist) ? prop.checklist : [];
    const checkedCount = checklist.filter((c) => Boolean(c.checked)).length;
    const isOnbid = (prop.source || '').includes('온비드');
    const isBankruptcy = (prop.source || '').includes('파산') || String(prop.case_number || '').includes('파산');
    const typeInfo = getConcretePropertyType(prop);
    const isFav = Boolean(prop.is_favorite);
    const engineLabel = prop.analysis_engine === 'gemini' ? 'Gemini AI + 규칙 검증' : '0원 규칙 엔진';
    const status = prop.status || (failCount === 0 ? '신건' : '진행중');
    const dday = calcDday(prop.sale_date);
    const rawTextStr = String(prop.raw_text || '');
    const explicit20 = /매수신청보증금[^\n.]{0,20}(?:2할|20%)|입찰보증금\s*20%/.test(rawTextStr);
    const explicit30 = /매수신청보증금[^\n.]{0,20}(?:3할|30%)|입찰보증금\s*30%/.test(rawTextStr);
    const depositRate = explicit30 ? 30 : (explicit20 ? 20 : Number(prop.deposit_rate || (status === '재매각' ? 20 : 10)));
    const appraisalWon = Number(prop.appraisal_price || 0);
    const minWon = Number(prop.min_price || 0);
    const depositWon = Math.round(minWon * (depositRate / 100));
    const discountWon = appraisalWon - minWon;
    const appraisalUnit = formatPyeongUnitPrice(prop.appraisal_price, prop.land_area_m2, prop.building_area_m2);
    const minUnit = formatPyeongUnitPrice(prop.min_price, prop.land_area_m2, prop.building_area_m2);
    const occupancyNote = cleanOccupancyNoteText(prop.occupancy_note);
    const appraisalDate = prop.appraisal_date ? formatSaleDate(prop.appraisal_date) : '감정평가서 기준일 참고';
    const addr = prop.address || prop.title || prop.region || '주소 미기재';
    const encRegionNews = encodeURIComponent(`${prop.region || ''} ${addr.split(' ').slice(0, 2).join(' ')} 부동산 개발`);
    const encYoutube = encodeURIComponent(`${addr.split(' ').slice(0, 3).join(' ')} 임장 경매`);
    const rounds = synthesizeRounds(prop);
    const nearbyRows = buildNearbyComparisonRows(prop);
    const viewCount = Number(prop.view_count ?? 150);
    const photos = getPropertyPhotos(prop);
    const portalLinks = getExternalPortalLinks(prop);

    const farmlandText = prop.farmland_cert_required === 0
      ? '농취증 불요 (도시지역·전용허가·비농지 판정)'
      : (prop.farmland_cert_required === 1 ? '농취증 제출 필수 (미제출 시 입찰보증금 몰수 위험)' : '해당 없음 (비농지)');
    const rsStr = String(prop.road_status || '');
    const rsRaw = String(prop.road_side_raw || '');
    let roadText = '정보 미기재 (지적도·토지이음 직접 확인 필요)';
    if (rsStr === '현황도로(사유지 주의)') {
      roadText = `🚨 현황도로(사유지 주의${rsRaw ? ' · 공부 ' + rsRaw : ''}) — 인접 공도 없음, 토지사용승낙서·도로 매입 확인 필수`;
    } else if (rsStr === '맹지' || prop.has_road_access === 0) {
      roadText = '🔴 맹지 (도로 미접면 — 건축 제한 및 주위토지통행권 확인 필요)';
    } else if (rsStr === '세로(차량불가)') {
      roadText = `⚠️ 세로(차량불가${rsRaw ? ' · ' + rsRaw : ''}) — 차량 진입 불가, 현장 도로폭 확인 필요`;
    } else if (rsStr === '접도(차량가능)' || rsStr === '접도 확인') {
      roadText = `접도(공부상 ${rsRaw || '차량가능'}) — 위 인접필지 공도·사도 소유구분 실조회 결과 반드시 교차 확인`;
    }
    const shareText = prop.is_share ? '지분 매각 (공유자 우선매수·공유물분할 검토)' : '전체 지분 (단독 소유권 이전)';

    const prevTabLabel = state.previousViewTab === 'map'
      ? '지도검색'
      : (state.previousViewTab === 'redev' ? '재개발·재건축' : '물건검색');
    el.detailBreadcrumb.textContent = `홈 > ${prevTabLabel} > ${prop.case_number || ''} (${typeInfo.combined})`;
    const hasRedev = Boolean(prop.redev_zone_name);
    const redevBadgeText = `재개발·${prop.redev_project_type || '정비구역'}`;
    const redevBadgeTitle = `${prop.redev_zone_name || ''}${prop.redev_stage ? ` · ${prop.redev_stage}` : ''}`;

    el.detailPageBody.innerHTML = `
      <!-- LEFT STICKY ANCHOR NAV -->
      <nav id="detailAnchorNav" class="madang-left-nav" aria-label="상세 섹션 이동">
        <div class="madang-left-nav-title">상세 목차</div>
        <a href="#sec-basic" class="madang-anchor-link active" data-sec="sec-basic">기본내역</a>
        <a href="#sec-signal" class="madang-anchor-link" data-sec="sec-signal">권리·공략분석</a>
        <a href="#sec-status" class="madang-anchor-link" data-sec="sec-status">현황정보</a>
        <a href="#sec-price" class="madang-anchor-link" data-sec="sec-price">시세분석</a>
        <a href="#sec-region" class="madang-anchor-link" data-sec="sec-region">지역·조례</a>
      </nav>

      <!-- CENTER MAIN CONTENT -->
      <div class="madang-center-col">
        <div id="detailClosedWarningSlot">
          ${/(낙찰|종결|취하|마감|목록제외|기일경과|취소|정지|종료|개찰)/.test(status) ? (() => {
            const rawV = prop.live_verified_at || prop.last_seen_at || prop.updated_at || '';
            const vd = rawV ? new Date(rawV) : new Date();
            const vStr = Number.isNaN(vd.getTime())
              ? rawV
              : `${vd.getFullYear()}-${String(vd.getMonth() + 1).padStart(2, '0')}-${String(vd.getDate()).padStart(2, '0')} ${String(vd.getHours()).padStart(2, '0')}:${String(vd.getMinutes()).padStart(2, '0')}`;
            return `
              <div class="closed-listing-alert" style="background:#fef2f2;border:2px solid #ef4444;border-radius:12px;padding:14px 18px;margin-bottom:14px;color:#991b1b;font-weight:700;display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
                <span>🔴 이미 낙찰·취하·종결된 물건입니다 (${escapeHtml(status)}) — 확인시각 ${escapeHtml(vStr)}</span>
                <span style="font-size:12px;font-weight:500;color:#b91c1c;">기본 검색(진행중 물건만 보기)에서 자동 제외됩니다.</span>
              </div>
            `;
          })() : ''}
        </div>
        <!-- 1. Top Summary Header -->
        ${(prop.is_share || rights.some((r) => String(r).includes('지분'))) ? `
          <div class="share-warning-banner" style="background:linear-gradient(90deg,#fef2f2,#fff1f2);border:2px solid #ef4444;border-radius:12px;padding:12px 16px;margin-bottom:12px;color:#991b1b;display:flex;flex-direction:column;gap:4px;">
            <div style="font-size:14px;font-weight:800;display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
              <span>🔴 공유지분 매각 물건 — 단독소유 불가 주의</span>
              <span style="background:#dc2626;color:#fff;padding:2px 8px;border-radius:999px;font-size:11.5px;">${escapeHtml(rights.find((r) => String(r).includes('지분')) || '공유지분')}</span>
            </div>
            <div style="font-size:12.5px;color:#7f1d1d;line-height:1.5;">
              ${prop.share_evidence ? `<strong>판별 근거:</strong> ${escapeHtml(prop.share_evidence)}<br>` : ''}
              타 공유자의 <strong>우선매수신고</strong> 변수가 있으며, 단독 신축·용도변경·매도 시 공유자 전원 동의 또는 <strong>공유물분할청구</strong> 절차가 필요합니다.
            </div>
          </div>
        ` : ''}
        <section class="madang-card madang-summary-header">
          <div class="summary-left">
            <div class="summary-badges-row">
              <span class="sale-pill">${isBankruptcy ? '[파산환가]' : '[매각]'}</span>
              <span class="source-badge ${isOnbid ? 'onbid' : (isBankruptcy ? 'bankruptcy' : '')}">${escapeHtml(prop.source || '대법원경매')}</span>
              <span class="status-badge ${statusBadgeClass(status)}">${escapeHtml(status)}</span>
              ${(prop.is_share || rights.some((r) => String(r).includes('지분'))) ? `<span style="background:#fee2e2;color:#b91c1c;border:1px solid #f87171;padding:3px 10px;border-radius:999px;font-size:12px;font-weight:800;">🔴 ${escapeHtml(rights.find((r) => String(r).includes('지분')) || '공유지분 매각')}</span>` : (String(prop.share_evidence || '').includes('공유 필지') ? '<span style="background:#fef3c7;color:#92400e;border:1px solid #fcd34d;padding:3px 10px;border-radius:999px;font-size:12px;font-weight:800;">⚠️ 공유 필지 (지분/전체 확인)</span>' : '')}
              ${(/공유물\s*분할|형식적\s*경매/.test(String(prop.raw_text || '')) || rights.some((r) => String(r).includes('형식적경매'))) ? '<span style="background:#fef3c7;color:#92400e;border:1px solid #fcd34d;padding:2px 8px;border-radius:999px;font-size:11.5px;font-weight:800;">⚠️ 형식적경매(공유물분할)</span>' : ''}
              ${(() => {
                const rawTs = prop.last_seen_at || prop.updated_at || '';
                if (!rawTs) return '';
                const d = new Date(rawTs);
                if (Number.isNaN(d.getTime())) return '';
                const mm = String(d.getMonth() + 1).padStart(2, '0');
                const dd = String(d.getDate()).padStart(2, '0');
                const hh = String(d.getHours()).padStart(2, '0');
                const mi = String(d.getMinutes()).padStart(2, '0');
                return `<span style="font-size:11px;color:#64748b;background:#f1f5f9;padding:2px 8px;border-radius:999px;">최근 동기화 ${mm}.${dd} ${hh}:${mi}</span>`;
              })()}
              ${hasRedev ? `<span class="redev-badge" title="${escapeHtml(redevBadgeTitle)}">${escapeHtml(redevBadgeText)} · ${escapeHtml(prop.redev_zone_name)}</span>` : ''}
              ${dday ? `<span class="ratio-pill">${escapeHtml(dday)}</span>` : ''}
              <span class="case-copy-group">
                <span class="summary-case-no">${escapeHtml(prop.case_number || '-')}</span>
                <button type="button" class="btn-copy-inline" id="btnCopyCaseNo">복사</button>
              </span>
            </div>

            <div class="summary-address-row">
              <h1 class="summary-address-title">${escapeHtml(addr)}</h1>
              <button type="button" class="btn-copy-inline" id="btnCopyAddressHeader">복사</button>
            </div>

            <p class="summary-subtitle">
              ${escapeHtml(prop.title || '')} · ${escapeHtml(prop.court_name || prop.source || '')}
            </p>
          </div>

          <div class="summary-meta-grid-3x2">
            <div class="meta-cell">
              <span class="meta-cell-label">용도·지목</span>
              <span class="meta-cell-val">${escapeHtml(typeInfo.combined)}</span>
            </div>
            <div class="meta-cell">
              <span class="meta-cell-label">입찰마감</span>
              <span class="meta-cell-val">${escapeHtml(formatSaleDate(prop.sale_date))}</span>
            </div>
            <div class="meta-cell">
              <span class="meta-cell-label">토지면적(평)</span>
              <span class="meta-cell-val">${escapeHtml(formatPyeongOnly(prop.land_area_m2))}</span>
            </div>
            <div class="meta-cell">
              <span class="meta-cell-label">건물면적(평)</span>
              <span class="meta-cell-val">${escapeHtml(formatPyeongOnly(prop.building_area_m2))}</span>
            </div>
            <div class="meta-cell">
              <span class="meta-cell-label">감정가</span>
              <span class="meta-cell-val">${escapeHtml(formatKRWShort(prop.appraisal_price))}</span>
            </div>
            <div class="meta-cell">
              <span class="meta-cell-label">최저가(%)</span>
              <span class="meta-cell-val blue">${escapeHtml(formatKRWShort(prop.min_price))} ${rate ? `(${rate}%)` : ''}</span>
            </div>
          </div>
        </section>

        <!-- 2. Media + Mini Map Row (3 Cards) -->
        <section class="madang-media-row">
          <div class="media-card">
            <div class="media-card-head">
              <span>${photos.length ? `물건 사진 (${photos.length}장)` : '물건 시각 미리보기'}</span>
              <button type="button" class="media-badge-link" data-open-lightbox="0">크게보기 ⤢</button>
            </div>
            ${photos.length > 0 ? `
              <div class="media-photo-stage" data-open-lightbox="0" title="클릭하여 사진 크게 보기">
                <img class="media-real-photo" src="${escapeHtml(photos[0])}" alt="${escapeHtml(prop.title || addr)} 사진 1" />
                <span class="media-photo-pill">1 / ${photos.length}</span>
              </div>
            ` : `
              <div class="media-card-body">
                <div class="media-svg-stage media-placeholder-stage" data-open-lightbox="0" title="클릭하여 사진 뷰어 열기 / PDF 사진추출">
                  ${renderPropertySvg(prop.property_type)}
                  <span class="media-placeholder-hint">클릭하여 사진 크게보기 · 추출</span>
                </div>
                <div class="media-kv-mini"><span>토지</span><strong>${escapeHtml(formatAreaCell(prop.land_area_m2))}</strong></div>
                <div class="media-kv-mini"><span>건물</span><strong>${escapeHtml(formatAreaCell(prop.building_area_m2))}</strong></div>
              </div>
            `}
            <div class="media-card-footer">
              <button type="button" id="btnDetailPhotoUpload" class="btn-photo-extract">
                + 사진 / 감정평가서 PDF 사진추출
              </button>
              <input type="file" id="detailPhotoFileInput" accept=".jpg,.jpeg,.png,.webp,.pdf" hidden />
            </div>
          </div>

          <div class="media-card">
            ${photos.length >= 2 ? `
              <div class="media-card-head">
                <span>현장 사진 2</span>
                <span class="grade-badge grade-${escapeHtml(gradeKey)}">${escapeHtml(gradeBadgeText)}</span>
              </div>
              <div class="media-photo-stage" data-open-lightbox="1" title="클릭하여 2번 사진 크게 보기">
                <img class="media-real-photo" src="${escapeHtml(photos[1])}" alt="${escapeHtml(prop.title || addr)} 사진 2" />
                ${photos.length > 2
                  ? `<span class="media-more-badge">+${photos.length - 2}장 더보기</span>`
                  : `<span class="media-photo-pill">2 / ${photos.length}</span>`}
              </div>
              <div class="media-card-footer">
                <span style="font-size:11.5px; font-weight:700; color:var(--text-secondary);">${escapeHtml(gradeLabel(grade))}</span>
                <button type="button" class="media-badge-link" data-open-lightbox="1">전체 ${photos.length}장 보기</button>
              </div>
            ` : `
              <div class="media-card-head">
                <span>권리 · 공략 시그널 요약</span>
                <span class="grade-badge grade-${escapeHtml(gradeKey)}">${escapeHtml(grade === '미분석' ? '미분석' : `${grade}등급`)}</span>
              </div>
              <div class="media-card-body">
                <div class="signal-gauge-wrap">
                  ${renderSignalGaugeSvg(grade, score)}
                  <div class="signal-gauge-info">
                    <strong style="font-size:13px; color:var(--text-primary);">${escapeHtml(gradeLabel(grade))}</strong>
                    <span style="font-size:11.5px; color:var(--text-muted);">${escapeHtml(engineLabel)}</span>
                    <div class="signal-gauge-tags">
                      ${rights.slice(0, 3).map((r) => `<span class="right-tag ${getRightCategoryClass(getRightMeta(r).category)}">${escapeHtml(r)}</span>`).join('')}
                      ${!rights.length ? '<span class="attr-tag tag-good">특수권리 없음</span>' : ''}
                    </div>
                  </div>
                </div>
                <div class="signal-gauge-tags">
                  ${attrTags.slice(0, 4).map((t) => `<span class="attr-tag">${escapeHtml(t)}</span>`).join('')}
                </div>
              </div>
            `}
          </div>

          <div class="media-card">
            <div class="media-card-head">
              <span>위치 미니맵</span>
              <div id="detailMiniMapHeaderControls" class="mini-map-head-controls"></div>
            </div>
            <div id="detailMiniMapContainer" class="mini-map-canvas"></div>
            <div class="mini-map-footer">
              <a class="btn-naver" ${buildSmartLinkAttrs(portalLinks.naverMap)}>네이버지도 ↗</a>
              <a class="btn-kakao" ${buildSmartLinkAttrs(portalLinks.kakaoMap)}>다음(카카오) ↗</a>
              <a class="btn-disco" style="background:#0f766e;color:#ffffff;border:1px solid #0d9488;border-radius:7px;padding:6px 8px;font-size:11.8px;font-weight:800;text-align:center;text-decoration:none;flex:1;" ${buildSmartLinkAttrs(portalLinks.disco)}>디스코 ↗</a>
            </div>
          </div>
        </section>

        <!-- 3. 3-Column Price Summary Strip -->
        <section class="madang-price-strip">
          <div class="price-strip-card">
            <span class="ps-label">감정평가액</span>
            <div class="ps-main">${escapeHtml(formatKRW(prop.appraisal_price))}</div>
            <span class="ps-sub">평당가 ${escapeHtml(appraisalUnit)}</span>
          </div>
          <div class="price-strip-card highlight-blue">
            <span class="ps-label">${isBankruptcy ? '최저매각가격 (파산환가)' : (isOnbid ? '최저입찰가 (공매)' : '최저매각가격 (경매)')}</span>
            <div class="ps-main blue">
              <span>${escapeHtml(formatKRW(prop.min_price))}</span>
              ${rate ? `<span class="ratio-pill">${rate}%</span>` : ''}
            </div>
            <span class="ps-sub">평당가 ${escapeHtml(minUnit)} · 유찰 ${failCount}회</span>
          </div>
          <div class="price-strip-card highlight-grade-${escapeHtml(gradeKey)}">
            <span class="ps-label">공략 시그널 · 예상 할인폭</span>
            <div class="ps-main">
              <span class="grade-pill-solid grade-${escapeHtml(gradeKey)}">${escapeHtml(gradeBadgeText)}</span>
            </div>
            <span class="ps-sub">${appraisalWon > 0 && minWon > 0 ? (discountWon === 0 ? '할인 없음 (감정가 100% · 유찰 0회)' : (discountWon < 0 ? `감정가 대비 +${escapeHtml(formatKRW(Math.abs(discountWon)))} (감정가 초과)` : `감정가 대비 할인액 ${escapeHtml(formatKRW(discountWon))}`)) : '감정가 정보 확인 필요'}</span>
          </div>
        </section>

        <!-- 4. #sec-basic 기본내역 -->
        <section id="sec-basic" class="madang-card">
          <div class="madang-section-head">
            <h2 class="madang-section-title">기본내역</h2>
            <span class="madang-section-sub">${escapeHtml(prop.case_number || '')} · ${escapeHtml(prop.court_name || prop.source || '')}</span>
          </div>

          <div class="madang-basic-split">
            <div class="kv-grid-2">
              <div class="kv-pair"><div class="kv-k">용도·지목</div><div class="kv-v">${escapeHtml(typeInfo.combined)}</div></div>
              <div class="kv-pair"><div class="kv-k">대상</div><div class="kv-v">${(() => {
                const isSh = Boolean(prop.is_share) || rights.some((r) => String(r).includes('지분'));
                const isFormal = /공유물\s*분할|형식적\s*경매/.test(String(prop.raw_text || '')) || rights.some((r) => String(r).includes('형식적경매'));
                const shEv = String(prop.share_evidence || '').trim();
                if (isSh && isFormal) return `<div style="display:flex;flex-direction:column;gap:2px;"><strong style="color:#b91c1c;">🔴 공유지분 · 형식적경매(공유물분할)</strong>${shEv ? `<span style="font-size:11px;color:#991b1b;font-weight:500;line-height:1.35;">${escapeHtml(shEv)}</span>` : ''}</div>`;
                if (isSh) return `<div style="display:flex;flex-direction:column;gap:2px;"><strong style="color:#b91c1c;">🔴 공유지분 매각 (단독소유 불가 주의)</strong>${shEv ? `<span style="font-size:11px;color:#991b1b;font-weight:500;line-height:1.35;">${escapeHtml(shEv)}</span>` : ''}</div>`;
                if (isFormal) return '<strong style="color:#b45309;">⚠️ 형식적경매 (공유물분할 · 지분별 가압류·인수 확인)</strong>';
                if (shEv.includes('공유 필지')) return `<div style="display:flex;flex-direction:column;gap:2px;"><strong style="color:#b45309;">⚠️ 공유 필지 (지분/전체 매각 여부 원문 확인)</strong><span style="font-size:11px;color:#92400e;font-weight:500;line-height:1.35;">${escapeHtml(shEv)}</span></div>`;
                const hasBldg = Number(prop.building_area_m2 || 0) > 0;
                const isLandOnly = !hasBldg && /(임야|토지|농지|대지|전|답|과수원|잡종지)/.test(String(prop.property_type || ''));
                return isLandOnly ? '토지 전체 (단독소유)' : '전체 (토지·건물 일괄)';
              })()}</div></div>
              <div class="kv-pair"><div class="kv-k">토지 면적</div><div class="kv-v">${escapeHtml(formatAreaCell(prop.land_area_m2))}</div></div>
              <div class="kv-pair"><div class="kv-k">건물 면적</div><div class="kv-v">${escapeHtml(formatAreaCell(prop.building_area_m2))}</div></div>
              <div class="kv-pair"><div class="kv-k">감정일</div><div class="kv-v">${escapeHtml(appraisalDate)}</div></div>
              <div class="kv-pair"><div class="kv-k">보증금(${depositRate}%)</div><div class="kv-v">${escapeHtml(formatKRW(depositWon))}</div></div>
              <div class="kv-pair"><div class="kv-k">처분방식</div><div class="kv-v">${isBankruptcy ? '파산관재인 환가매각 (채무자회생법)' : (isOnbid ? '압류재산 공매 (국세징수법)' : '임의/강제경매 (민사집행법)')}</div></div>
              <div class="kv-pair"><div class="kv-k">입찰방법</div><div class="kv-v">${isBankruptcy ? '관재인 공고 방식 (자체입찰/수의계약)' : (isOnbid ? '온비드 전자입찰' : '법원 기일입찰')}</div></div>
              <div class="kv-pair"><div class="kv-k">${isBankruptcy ? '입찰/공고마감일' : (isOnbid ? '입찰마감일' : '매각기일')}</div><div class="kv-v">${escapeHtml(formatSaleDate(prop.sale_date))} ${dday ? `(${escapeHtml(dday)})` : ''}</div></div>
              <div class="kv-pair"><div class="kv-k">명도 절차</div><div class="kv-v" style="color:${(isOnbid || isBankruptcy) ? '#b45309' : '#0f766e'};font-weight:700;">${isBankruptcy ? '관재인 인도 협의 (법원 인도명령 미적용 주의)' : (isOnbid ? '인도명령 불가 (명도소송 필요)' : '법원 인도명령 가능')}</div></div>
              <div class="kv-pair"><div class="kv-k">집행기관</div><div class="kv-v">${escapeHtml(prop.court_name || prop.source || '-')}</div></div>
            </div>

            <div class="round-timeline-box">
              <div class="round-timeline-head">
                <span>${isBankruptcy ? '파산관재인 환가매각 진행 내역' : (isOnbid ? '공매 예정 회차 내역' : '매각 기일 회차 내역')}</span>
                <span class="ratio-pill">유찰 ${failCount}회</span>
              </div>
              <div class="round-timeline">
                ${rounds.map((r) => `
                  <div class="round-step ${r.isCurrent ? 'current' : ''}">
                    <span class="round-badge">${r.roundNum}회차</span>
                    <div class="round-price-col">
                      <span class="round-price-val">${escapeHtml(formatKRWShort(r.price))} (${r.pct}%)</span>
                      <span class="round-date-sub">${escapeHtml(r.dateLabel)}</span>
                    </div>
                    <span class="round-state-pill">${escapeHtml(r.label)}</span>
                  </div>
                `).join('')}
              </div>
            </div>
          </div>
        </section>

        <!-- 5. #sec-signal 권리·공략분석 (Core Weapon) -->
        <section id="sec-signal" class="madang-card">
          <div class="madang-section-head">
            <h2 class="madang-section-title">권리·공략분석</h2>
            <span class="engine-badge">${escapeHtml(engineLabel)}</span>
          </div>

          <div class="disclaimer-banner" role="note" style="margin-bottom:14px;">
            <span>⚠</span>
            <span>본 지표 및 요약은 공공데이터·업로드 서류의 단순 정보 정리 보조 도구이며 <strong>변호사법상 법률 자문·권리분석 감정서·입찰 보증이 아닙니다.</strong> 최종 권리확인(등기부등본·${isBankruptcy ? '파산관재인 매각공고문' : (isOnbid ? '공매재산명세서' : '매각물건명세서')}·현장임장) 및 입찰 판단 책임은 이용자 본인(또는 변호사·법무사·공인중개사 검토)에 있습니다.</span>
          </div>
          ${isBankruptcy ? `
            <div style="margin-bottom:14px;padding:11px 14px;border-radius:10px;background:#f5f3ff;border:1px solid #c4b5fd;color:#4c1d95;font-size:12.5px;line-height:1.55;">
              <strong>⚖️ 파산관재인 환가매각 (채무자회생법) 핵심 주의사항:</strong> 본 물건은 법원 민사집행 경매가 아닌 <strong>파산관재인 환가매각(자체입찰/수의계약)</strong> 절차입니다. <strong>법원 인도명령이 적용되지 않으므로</strong> 관재인 인도 협의 조건, 별제권(근저당·가압류) 말소 조건 및 매각공고문을 반드시 직접 확인하세요.
            </div>
          ` : ''}
          ${isOnbid ? `
            <div style="margin-bottom:14px;padding:11px 14px;border-radius:10px;background:#eff6ff;border:1px solid #bfdbfe;color:#1e3a8a;font-size:12.5px;line-height:1.55;">
              <strong>⚖️ 온비드 공매 vs 법원경매 핵심 차이 주의:</strong> 공매는 <strong>인도명령 제도가 없어</strong> 점유자가 퇴거하지 않으면 명도소송(건물인도소송)이 필요합니다. 또한 <strong>매각물건명세서·현황조사서 대신 「공매재산명세서」</strong>와 <strong>배분요구종기·당해세(국세/지방세 우선배분)</strong>를 최우선 확인하세요.
            </div>
          ` : ''}

          <div class="signal-hero grade-${escapeHtml(gradeKey)}" style="margin-bottom:16px;">
            <div class="signal-hero-top">
              <div class="signal-grade-large">
                <span class="grade-pill-solid grade-${escapeHtml(gradeKey)}">${escapeHtml(gradeLabel(grade))}</span>
                <div class="score-display">${score}<span> / 100점</span></div>
              </div>
              <span class="ratio-pill">최저가율 ${rate ? `${rate}%` : '-'}</span>
            </div>
            <div class="score-bar-track" aria-label="공략 점수 ${score}점">
              <div class="score-bar-fill grade-${escapeHtml(gradeKey)}" style="width: ${score}%"></div>
            </div>
            <p class="signal-summary-text">${escapeHtml(prop.signal_summary || '요약 정보 없음')}</p>
          </div>

          <div id="sec-rights">
            <div id="detailParcelIntelCard">
              <div class="parcel-intel-card" style="color:#64748b;font-size:12.5px;">
                🛣 인접도로 국유지/사유지 · 본건 소유구분 · 공유인수 · 도시계획도로 · 적용법률 실시간 조회 중...
              </div>
            </div>
          </div>
          <div id="roadLegalAuditSlot"></div>

          <div class="detail-section" style="margin-bottom:16px;">
            <div class="section-header">
              <h3 class="section-title">서류상 허점 · 포착 근거 (${reasons.length}건)</h3>
            </div>
            ${reasons.length ? `
              <ul class="reason-list">
                ${reasons.map((r) => `
                  <li class="reason-item">
                    <span class="reason-bullet">▸</span>
                    <span>${escapeHtml(r)}</span>
                  </li>
                `).join('')}
              </ul>
            ` : '<p class="detail-address">포착된 세부 근거가 없습니다.</p>'}
          </div>

          ${rights.length ? `
            <div class="detail-section" style="margin-bottom:16px;">
              <div class="section-header">
                <h3 class="section-title">적용 12대 특수상황 가이드 (${rights.length}건)</h3>
              </div>
              <div class="rights-guide-list">
                ${rights.map((r) => {
                  const meta = getRightMeta(r);
                  const catCls = getRightCategoryClass(meta.category);
                  return `
                    <div class="rights-guide-item">
                      <div class="rights-guide-badges">
                        <span class="rights-cat-pill">${escapeHtml(meta.category)}</span>
                        <span class="right-tag ${catCls}">${escapeHtml(r)}</span>
                      </div>
                      <span class="rights-guide-desc">${escapeHtml(meta.description)}</span>
                    </div>
                  `;
                }).join('')}
              </div>
            </div>
          ` : ''}

          <div class="detail-section" style="margin-bottom:16px;">
            <div class="section-header">
              <h3 class="section-title">인용 대법원 판례 (OPEN LAW 원문 링크)</h3>
            </div>
            ${precedents.length ? `
              <div class="precedent-list">
                ${precedents.map((p) => `
                  <div class="precedent-card">
                    <div class="precedent-top">
                      <span class="precedent-case">${escapeHtml(p.case_no || '판례')}</span>
                      ${p.url ? `
                        <a class="btn-mini" href="${escapeHtml(p.url)}" target="_blank" rel="noopener noreferrer">
                          OPEN LAW 원문 ↗
                        </a>
                      ` : ''}
                    </div>
                    <h4 class="precedent-title">${escapeHtml(p.title || '')}</h4>
                    <p class="precedent-point">${escapeHtml(p.point || '')}</p>
                  </div>
                `).join('')}
              </div>
            ` : '<p class="detail-address">연결된 판례가 없습니다.</p>'}
          </div>

          ${(() => {
            const gpb = prop.galmaegi_playbook || {};
            const gCases = Array.isArray(gpb.cases) ? gpb.cases : [];
            const gCats = Array.isArray(gpb.categories) ? gpb.categories : [];
            if (!gCases.length) return '';
            return `
              <div class="detail-section galmaegi-section" style="margin-bottom:16px;">
                <div class="section-header">
                  <h3 class="section-title">🎯 실전 권리 공략 · 해결 전략 & 주의 가이드</h3>
                  <span class="galmaegi-cat-meta">${escapeHtml(gCats.join(' · '))}</span>
                </div>
                <div class="galmaegi-playbook-list">
                  ${gCases.map((c) => {
                    const isTrap = c.kind === '주의·함정' || c.kind === '함정·주의';
                    const badgeCls = isTrap ? 'galmaegi-badge-trap' : 'galmaegi-badge-profit';
                    const badgeTxt = isTrap ? '⚠️ 핵심 주의사항' : '✅ 해결 · 공략 전략';
                    return `
                      <div class="galmaegi-case-card ${isTrap ? 'is-trap' : 'is-profit'}">
                        <div class="galmaegi-case-top">
                          <span class="galmaegi-badge ${badgeCls}">${badgeTxt}</span>
                          ${c.category ? `<span class="galmaegi-hl">${escapeHtml(c.category)}</span>` : ''}
                        </div>
                        <h4 class="galmaegi-case-title">${escapeHtml(c.title || '')}</h4>
                        <p class="galmaegi-case-summary">${escapeHtml(c.summary || '')}</p>
                      </div>
                    `;
                  }).join('')}
                </div>
              </div>
            `;
          })()}

          <div class="detail-section prop-qa-section" style="margin-bottom:16px;">
            <div class="section-header">
              <h3 class="section-title">💬 이 물건에 대해 AI에게 물어보기 (허가·수익·권리 맞춤 답변)</h3>
            </div>
            <div class="prop-qa-quick-chips">
              <button type="button" class="prop-qa-chip" data-ask="이 땅에 어떤 용도로 허가를 낼 수 있고 핵심 허가조건은 뭔가요?">📋 뭘 허가낼 수 있나요?</button>
              <button type="button" class="prop-qa-chip" data-ask="이 물건으로 가장 수익을 많이 볼 수 있는 활용 시나리오 Top 3를 알려주세요.">💰 최고 수익 활용법 Top 3</button>
              <button type="button" class="prop-qa-chip" data-ask="이 물건의 숨은 함정과 적정 입찰가 계산 기준을 알려주세요.">⚠️ 숨은 함정 & 적정 입찰가</button>
              <button type="button" class="prop-qa-chip" data-ask="도로·맹지·농취증·지분 문제가 있다면 현실적인 해결 방법을 알려주세요.">🛣️ 도로·농취증·지분 해결법</button>
            </div>
            <div id="propAskHistory" class="prop-qa-history hidden"></div>
            <form id="propAskForm" class="prop-qa-form" data-prop-id="${escapeHtml(String(prop.id || ''))}">
              <input type="text" id="propAskInput" class="prop-qa-input" placeholder="예: 여기에 애견운동장이나 농막 놓고 수익 낼 수 있을까? / 입찰 얼마까지 써야 안전해?" autocomplete="off" />
              <button type="submit" id="btnPropAskSubmit" class="btn btn-primary btn-sm">질문하기</button>
            </form>
          </div>

          ${(() => {
            const docsList = Array.isArray(prop.documents) ? prop.documents : [];
            const hasRealRegistryPdf = docsList.some((d) => d && d.doc_type === '등기부등본');
            const reg = prop.registry_analysis || {};
            const entries = Array.isArray(reg.entries) ? reg.entries : [];
            const hasRealOnbidRegistry = !reg.synthesized && entries.length > 0 && String(reg.source_label || '').includes('온비드');
            const cleanRaw = String(prop.raw_text || '').replace(/<!--[\s\S]*?-->/g, '').trim();
            const remarkMatch = cleanRaw.match(/비고\/특수권리:\s*([^\n]+(?:\n(?!\[)[^\n]+)*)/);
            const courtRemark = remarkMatch ? remarkMatch[1].trim() : '';
            const remarkBoxHtml = (courtRemark && courtRemark !== '기재 없음') ? `
              <div style="margin-top:10px;padding:10px 12px;border-radius:8px;background:#f8fafc;border:1px solid #cbd5e1;font-size:12.5px;line-height:1.55;color:#1e293b;">
                <div style="font-weight:700;color:#0f172a;margin-bottom:4px;">📌 ${isOnbid ? '공매 유의사항 참고 단서 (원문)' : '법원 비고 참고 단서 (원문)'}</div>
                <div style="white-space:pre-wrap;">${escapeHtml(courtRemark)}</div>
              </div>` : '';

            if (!hasRealRegistryPdf && !hasRealOnbidRegistry) {
              return `
          <div class="detail-section">
            <div class="section-header">
              <h3 class="section-title">등기부등본 권리분석표 (갑구·을구 말소기준권리)</h3>
              <span class="reg-risk-badge reg-risk-warn">등기부 미등록 · 확인 불가</span>
            </div>
            <div style="padding:14px 16px;border-radius:10px;background:#fffbeb;border:1px solid #fcd34d;color:#92400e;">
              <div style="font-weight:700;font-size:13.5px;margin-bottom:6px;">⚠️ 등기부등본 미등록 — 말소기준권리 및 갑구·을구 인수 권리 확인 불가</div>
              <div style="font-size:12.5px;line-height:1.5;margin-bottom:10px;">
                대법원 인터넷등기소는 건당 열람 수수료·보안문자가 있어 자동 무료 수집이 불가합니다. 아래 버튼으로 인터넷등기소에서 PDF를 내려받아 올리면 <strong>갑구·을구 멀티라인 정밀 파서</strong>가 말소된 순위를 제거하고 말소기준권리·인수/소멸·신탁·지분을 즉시 분석합니다.
              </div>
              <div style="display:flex;gap:8px;flex-wrap:wrap;">
                <a class="btn btn-outline btn-xs" href="http://www.iros.go.kr" target="_blank" rel="noopener noreferrer" style="text-decoration:none;background:#fff;">인터넷등기소 열기 ↗</a>
                <button type="button" class="btn btn-primary btn-xs" data-open-doc="등기부등본">+ 등기부등본 PDF 올리기</button>
              </div>
            </div>
            ${remarkBoxHtml}
          </div>`;
            }

            const base = reg.base_right;
            const riskCls = reg.risk_level === '고위험' ? 'reg-risk-high' : reg.risk_level === '주의' ? 'reg-risk-warn' : 'reg-risk-safe';
            const regSourceBadge = hasRealRegistryPdf
              ? '(실제 등기부등본 PDF 정밀 분석 완료)'
              : '(온비드 공식 등기권리목록 자동 분석 — 입찰 전 인터넷등기소 PDF 최종 확인 권장)';
            return `
          <div class="detail-section">
            <div class="section-header">
              <h3 class="section-title">등기부등본 권리분석표 (갑구·을구 말소기준권리)</h3>
              <div style="display:flex;gap:8px;align-items:center;">
                <span class="reg-risk-badge ${riskCls}">${escapeHtml(reg.risk_level || '확인')} · 인수위험 ${reg.assumed_count || 0}건 / 소멸 ${reg.extinguished_count || 0}건</span>
                <button type="button" class="btn btn-outline btn-xs" data-open-doc="등기부등본">+ 등기부등본 PDF 분석</button>
              </div>
            </div>
            <div class="reg-summary-bar">
              <div><strong>말소기준권리:</strong> ${base ? `${escapeHtml(base.date)} ${escapeHtml(base.right)} (${escapeHtml(base.holder)}${base.amount_won ? ', ' + formatKRW(base.amount_won) : ''})` : '확인 필요'}</div>
              <div class="reg-summary-note">${escapeHtml(reg.summary || '')} <span class="reg-real-tag">${escapeHtml(regSourceBadge)}</span></div>
            </div>
            ${entries.length ? `
              <div class="reg-table-wrap">
                <table class="reg-table">
                  <thead>
                    <tr>
                      <th>접수일자</th>
                      <th>구분</th>
                      <th>등기목적</th>
                      <th>권리자 · 금액</th>
                      <th>인수/소멸 판정</th>
                    </tr>
                  </thead>
                  <tbody>
                    ${entries.map((en) => {
                      const stCls = en.status === '인수위험' ? 'reg-st-assume' : en.status === '말소기준' ? 'reg-st-base' : en.status === '소멸' ? 'reg-st-ext' : 'reg-st-check';
                      return `
                        <tr>
                          <td class="reg-td-date">${escapeHtml(en.date || '-')}</td>
                          <td><span class="reg-sec-pill">${escapeHtml(en.section || '갑구')}</span></td>
                          <td><strong>${escapeHtml(en.right || '-')}</strong></td>
                          <td>${escapeHtml(en.holder || '-')}${en.amount_won ? ` · <strong>${formatKRW(en.amount_won)}</strong>` : ''}</td>
                          <td><span class="reg-st-pill ${stCls}" title="${escapeHtml(en.reason || '')}">${escapeHtml(en.status || '확인')}</span></td>
                        </tr>
                      `;
                    }).join('')}
                  </tbody>
                </table>
              </div>
            ` : ''}
            ${remarkBoxHtml}
          </div>`;
          })()}

          <div class="detail-section">
            <div class="section-header">
              <h3 class="section-title">${isBankruptcy ? '임장·파산관재인 공고 확인 킬러 체크리스트 (3단계)' : (isOnbid ? '임장·공매(온비드) 열람 킬러 체크리스트 (3단계)' : '임장·법원 열람 킬러 체크리스트 (3단계)')}</h3>
              <span id="checklistProgress" class="checklist-progress">${checkedCount} / ${checklist.length} 완료</span>
            </div>
            <div class="checklist-items" id="checklistContainer">
              ${checklist.map((item, idx) => {
                let txt = String(item.text || '');
                if (isBankruptcy) {
                  txt = txt
                    .replace(/매각물건명세서·현황조사서·감정평가서\s*3종\s*원본/g, '파산관재인 매각공고문·감정평가서·등기부등본(별제권 말소 조건 포함)')
                    .replace(/매각물건명세서/g, '파산관재인 매각공고문')
                    .replace(/현황조사서/g, '파산관재인 현황안내문')
                    .replace(/인도명령/g, '관재인 인도 협의(법원 인도명령 미적용)')
                    .replace(/법원 기록 열람/g, '파산관재인 사무실 매각조건·명도조건 확인');
                } else if (isOnbid) {
                  txt = txt
                    .replace(/매각물건명세서·현황조사서·감정평가서\s*3종\s*원본/g, '공매재산명세서·감정평가서·등기부등본 원본(배분요구종기·당해세 포함)')
                    .replace(/매각물건명세서/g, '공매재산명세서')
                    .replace(/현황조사서/g, '공매공고문·재산명세서')
                    .replace(/인도명령/g, '명도협의·명도소송(공매 인도명령 불가)')
                    .replace(/법원 기록 열람/g, '온비드 공매재산명세서·배분요구종기 확인');
                }
                return `
                <label class="checklist-item ${item.checked ? 'checked' : ''}">
                  <input type="checkbox" data-idx="${idx}" ${item.checked ? 'checked' : ''} />
                  <span class="checklist-text">${escapeHtml(txt)}</span>
                </label>
              `;
              }).join('')}
            </div>
          </div>
        </section>

        <!-- 6. #sec-status 현황정보 -->
        <section id="sec-status" class="madang-card">
          <div class="madang-section-head">
            <h2 class="madang-section-title">현황정보 · 개발행위허가 물리요건</h2>
            <span class="madang-section-sub">경사도 · 표고 · 형상 · 입목축적 · 배수 · 면적 · 이용현황</span>
          </div>
          ${(() => {
            const df = prop.development_feasibility;
            if (!df || !Array.isArray(df.checks) || !df.checks.length) return '';
            const lvBg = df.level === 'danger' ? '#fef2f2' : (df.level === 'warn' ? '#fffbeb' : '#f0fdf4');
            const lvBd = df.level === 'danger' ? '#fca5a5' : (df.level === 'warn' ? '#fcd34d' : '#86efac');
            const lvFg = df.level === 'danger' ? '#991b1b' : (df.level === 'warn' ? '#92400e' : '#166534');
            const ord = df.municipality_slope_limit || {};
            return `
              <div style="border:1.5px solid ${lvBd};background:${lvBg};border-radius:12px;padding:13px 15px;margin-bottom:14px;">
                <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px;">
                  <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                    <strong style="font-size:14px;color:${lvFg};">⛰️ 개발행위허가 · 산지 경사도 8대 물리·법적 요건</strong>
                    <span style="padding:2px 9px;border-radius:999px;font-size:11.5px;font-weight:800;background:#fff;border:1px solid ${lvBd};color:${lvFg};">${escapeHtml(df.grade || '')}</span>
                  </div>
                  ${ord.ordinance_url ? `<a href="${escapeHtml(ord.ordinance_url)}" target="_blank" rel="noopener noreferrer" style="padding:4px 10px;border-radius:7px;background:#0f172a;color:#fff;font-size:11.5px;font-weight:700;text-decoration:none;">📜 ${escapeHtml(ord.municipality || '관할')} 도시계획조례 ↗</a>` : ''}
                </div>
                <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:6px;margin-bottom:10px;">
                  <div style="background:#fff;border:1px solid #e2e8f0;border-radius:8px;padding:7px 10px;">
                    <div style="font-size:10.8px;color:#64748b;font-weight:700;">국토부 공적 지형고저</div>
                    <div style="font-size:13.5px;font-weight:800;color:${(df.topo_height === '급경사' || df.topo_height === '고지') ? '#dc2626' : '#0f172a'};">${escapeHtml(df.topo_height || '미기재')}</div>
                  </div>
                  <div style="background:#fff;border:1px solid #e2e8f0;border-radius:8px;padding:7px 10px;">
                    <div style="font-size:10.8px;color:#64748b;font-weight:700;">DEM 경사도 · 해발표고</div>
                    <div style="font-size:13px;font-weight:800;color:#0f172a;">${df.slope_deg !== null && df.slope_deg !== undefined ? `${df.slope_deg}°` : '미측정'}${df.elevation_m !== null && df.elevation_m !== undefined ? ` · 해발 ${df.elevation_m}m` : ''}</div>
                  </div>
                  <div style="background:#fff;border:1px solid #e2e8f0;border-radius:8px;padding:7px 10px;">
                    <div style="font-size:10.8px;color:#64748b;font-weight:700;">관할 조례 경사도 상한</div>
                    <div style="font-size:13.5px;font-weight:800;color:#1d4ed8;">${escapeHtml(ord.municipality || '지자체')} ${ord.max_slope_deg || 25}° 이하</div>
                  </div>
                  <div style="background:#fff;border:1px solid #e2e8f0;border-radius:8px;padding:7px 10px;">
                    <div style="font-size:10.8px;color:#64748b;font-weight:700;">필지 형상 · 이용상황</div>
                    <div style="font-size:13px;font-weight:800;color:#0f172a;">${escapeHtml(df.topo_shape || '미기재')}${df.land_use_status ? ` · ${escapeHtml(df.land_use_status)}` : ''}</div>
                  </div>
                </div>
                <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(270px,1fr));gap:6px;">
                  ${df.checks.map((ck) => {
                    const cb = ck.level === 'danger' ? '#fee2e2' : (ck.level === 'warn' ? '#fef9c3' : (ck.level === 'ok' ? '#ecfdf5' : '#f8fafc'));
                    const bd = ck.level === 'danger' ? '#fca5a5' : (ck.level === 'warn' ? '#fde047' : (ck.level === 'ok' ? '#86efac' : '#e2e8f0'));
                    return `<div style="background:${cb};border:1px solid ${bd};border-radius:8px;padding:8px 10px;font-size:11.8px;line-height:1.5;color:#1e293b;">
                      <div style="font-weight:800;margin-bottom:2px;">${ck.icon || ''} ${escapeHtml(ck.title || '')}</div>
                      <div>${escapeHtml(ck.detail || '')}</div>
                    </div>`;
                  }).join('')}
                </div>
                <div style="margin-top:7px;font-size:11px;color:#64748b;">※ DEM 경사도는 Copernicus 90m 광역 표고 참고치이며, 실제 산지전용·개발행위허가 시 지자체 5m 격자 정밀 경사도 측량 및 입목축적조사서가 최종 기준입니다.</div>
              </div>
            `;
          })()}

          <div class="area-2col-box">
            <div class="area-stat-box">
              <span class="area-stat-label">토지 면적</span>
              <span class="area-stat-val">${escapeHtml(formatAreaCell(prop.land_area_m2))}</span>
            </div>
            <div class="area-stat-box">
              <span class="area-stat-label">건물 면적</span>
              <span class="area-stat-val">${escapeHtml(formatAreaCell(prop.building_area_m2))}</span>
            </div>
          </div>

          <div class="occupancy-box">
            <span>🔑</span>
            <span>명도책임: ${escapeHtml(occupancyNote)}</span>
          </div>

          <div class="status-blocks">
            <div class="status-block">
              <div class="status-block-title">[위치 및 부근현황]</div>
              <p class="status-block-text">
                본건은 <strong>${escapeHtml(addr)}</strong> 소재 <strong>${escapeHtml(typeInfo.combined)}</strong> 물건으로,
                집행기관은 ${escapeHtml(prop.court_name || prop.source || '관할 기관')}입니다.
                ${escapeHtml(prop.signal_summary || '')}
              </p>
            </div>
            <div class="status-block">
              <div class="status-block-title">[농취증·접도·지분 현황]</div>
              <p class="status-block-text">
                • 농취증: ${escapeHtml(farmlandText)}<br/>
                • 도로접면: ${escapeHtml(roadText)}<br/>
                • 소유형태: ${escapeHtml(shareText)}
              </p>
            </div>
            <div class="status-block">
              <div class="status-block-title">[서류 원문 발췌] ${prop.source_file ? `(${escapeHtml(prop.source_file)})` : ''}</div>
              <pre class="raw-text-box">${escapeHtml(prop.raw_text || '원문 텍스트가 없습니다.')}</pre>
            </div>
          </div>

          <table class="simple-data-table" aria-label="감정평가 요약">
            <thead>
              <tr>
                <th>구분</th>
                <th>기준일</th>
                <th>평가액</th>
                <th>평당 단가</th>
                <th>비고</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>감정평가액</td>
                <td>${escapeHtml(appraisalDate)}</td>
                <td><strong>${escapeHtml(formatKRW(prop.appraisal_price))}</strong></td>
                <td>${escapeHtml(appraisalUnit)}</td>
                <td>법원/감정기관 평가 기준</td>
              </tr>
              <tr class="is-subject-row">
                <td>현재 최저가</td>
                <td>${escapeHtml(formatSaleDate(prop.sale_date))}</td>
                <td><strong>${escapeHtml(formatKRW(prop.min_price))}</strong></td>
                <td>${escapeHtml(minUnit)}</td>
                <td>최저가율 ${rate ? `${rate}%` : '-'} (보증금 ${depositRate}%)</td>
              </tr>
            </tbody>
          </table>
        </section>

        <!-- 7. #sec-price 시세분석 -->
        <section id="sec-price" class="madang-card">
          <div class="madang-section-head">
            <h2 class="madang-section-title">시세분석</h2>
            <span class="madang-section-sub">본건 최저가 vs 인근 참고 시세 비교</span>
          </div>

          <div class="price-chart-box">
            ${buildPriceComparisonSvg(prop)}
          </div>

          <table class="simple-data-table" aria-label="인근 참고 시세 비교">
            <thead>
              <tr>
                <th>구분</th>
                <th>소재지 / 참고 기준</th>
                <th>면적</th>
                <th>가격</th>
                <th>평당가</th>
                <th>본건 최저가 대비</th>
              </tr>
            </thead>
            <tbody>
              ${nearbyRows.map((row) => `
                <tr class="${row.isSubject ? 'is-subject-row' : ''}">
                  <td>${escapeHtml(row.label)}</td>
                  <td>${escapeHtml(row.loc)}</td>
                  <td>${escapeHtml(formatAreaCell(row.areaM2))}</td>
                  <td><strong>${escapeHtml(formatKRW(row.price))}</strong></td>
                  <td>${escapeHtml(formatPyeongUnitPrice(row.price, row.areaM2, row.areaM2))}</td>
                  <td>${escapeHtml(row.gapText)}</td>
                </tr>
              `).join('')}
            </tbody>
          </table>
        </section>

        <!-- 8. #sec-region 지역·조례 -->
        <section id="sec-region" class="madang-card">
          <div class="madang-section-head">
            <h2 class="madang-section-title">지역·조례 · 토지이용계획</h2>
            <span class="madang-section-sub">${escapeHtml(prop.region || '해당 지역')} 국토부 VWorld 공식 토지이용계획 · 자치법규</span>
          </div>

          <div id="detailInlineLandUseBox" style="margin-bottom:14px;padding:12px 14px;border:1px solid #dbeafe;background:#f8fbff;border-radius:10px;font-size:12.5px;color:#475569;">
            🗺 국토교통부 VWorld 공식 토지이용계획·용도지역·지목 정보를 불러오는 중...
          </div>

          <div class="legal-links-bar">
            <div class="ordinance-info">
              <strong>${escapeHtml(prop.ordinance_query || `${prop.region || '해당 지역'} 관련 자치법규`)}</strong>
              <span>임장 전 건축·도시계획·개발행위 지자체 조례를 원클릭으로 확인하세요.</span>
            </div>
            <div class="legal-btn-group">
              ${prop.ordinance_url ? `
                <a class="btn btn-primary btn-sm" href="${escapeHtml(prop.ordinance_url)}" target="_blank" rel="noopener noreferrer">
                  관련 지자체 조례 조회 ↗
                </a>
              ` : ''}
              <a class="btn btn-outline btn-sm" href="${escapeHtml(state.openLawMcpUrl)}" target="_blank" rel="noopener noreferrer">
                OPEN LAW MCP ↗
              </a>
            </div>
          </div>

          <div class="region-quick-links">
            <a class="region-link-card" href="https://search.naver.com/search.naver?where=news&query=${encRegionNews}" target="_blank" rel="noopener noreferrer">
              <span>📰 네이버 지역 뉴스</span>
              <span>↗</span>
            </a>
            <a class="region-link-card" href="https://www.youtube.com/results?search_query=${encYoutube}" target="_blank" rel="noopener noreferrer">
              <span>▶ 유튜브 임장 검색</span>
              <span>↗</span>
            </a>
            <a class="region-link-card" ${buildSmartLinkAttrs(portalLinks.disco)}>
              <span>🏢 디스코 (DISCO 실거래·지적)${portalLinks.disco.isDirect ? '<span class="direct-link-tag">직결</span>' : ''}</span>
              <span>↗</span>
            </a>
            <button type="button" class="region-link-card" onclick="window.openLandUseModal(${prop.id});" style="width:100%;text-align:left;cursor:pointer;font-family:inherit;">
              <span>🗺 토지이음 · 토지이용계획 열람<span class="direct-link-tag">24시 즉시열람</span></span>
              <span>🔍</span>
            </button>
          </div>
        </section>
      </div>

      <!-- RIGHT STICKY QUICK-ACTION & EXTERNAL SITES SIDEBAR -->
      <aside class="madang-right-sidebar" aria-label="빠른 도구 및 외부 사이트">
        <div class="sidebar-card">
          <div class="quick-icon-grid">
            <button type="button" id="btnDetailShowOnMap" class="quick-icon-btn" title="지도검색 탭에서 이 물건 위치 보기">
              <span>🗺</span>
              <span>지도에서 보기</span>
            </button>
            <button type="button" id="btnDetailPrint" class="quick-icon-btn" title="상세 리포트 인쇄">
              <span>🖨</span>
              <span>인쇄</span>
            </button>
            <button type="button" id="btnDetailCopyAddr" class="quick-icon-btn" title="물건 주소 복사">
              <span>📋</span>
              <span>주소 복사</span>
            </button>
            <button type="button" id="btnDetailFav" class="quick-icon-btn ${isFav ? 'fav-active' : ''}" title="${isFav ? '관심물건 해제' : '관심물건 등록'}">
              <span>${isFav ? '❤️' : '🤍'}</span>
              <span>${isFav ? '관심 해제' : '관심물건'}</span>
            </button>
          </div>
          <div id="detailViewCountPill" class="view-count-pill">
            ⚡ 총 조회수 <strong>${viewCount.toLocaleString('ko-KR')}</strong>회
          </div>
          <div class="sidebar-ext-quick-grid" aria-label="핵심 외부사이트 바로가기">
            <a class="sidebar-ext-btn ext-disco" ${buildSmartLinkAttrs(portalLinks.disco)}>🏢 디스코 ↗</a>
            <button type="button" class="sidebar-ext-btn ext-primary" onclick="window.openLandUseModal(${prop.id});" style="cursor:pointer;font-family:inherit;">🗺 토지이음</button>
            <a class="sidebar-ext-btn" ${buildSmartLinkAttrs(portalLinks.kakaoMap)}>📍 카카오지도</a>
            <a class="sidebar-ext-btn" ${buildSmartLinkAttrs(portalLinks.kakaoRoadview)}>🚗 로드뷰</a>
            <a class="sidebar-ext-btn" ${buildSmartLinkAttrs(portalLinks.naverMap)}>🧭 네이버지도</a>
            <a class="sidebar-ext-btn" ${buildSmartLinkAttrs(portalLinks.bdsplanet)}>📊 플래닛</a>
          </div>
        </div>

        ${renderSidebarFavMenus(prop)}

        <button type="button" id="btnDeleteProperty" class="btn btn-danger-outline btn-sm sidebar-delete-btn" data-id="${prop.id}">
          🗑 물건 삭제
        </button>
      </aside>
    `;

    // Initialize mini-map
    renderDetailMiniMap(prop);

    // Load 24/7 MOLIT VWorld Land-Use Plan directly into #sec-region
    loadInlineLandUseSection(prop.id);

    // Update top sync button label dynamically by source (Onbid vs Court vs Bankruptcy)
    const topSyncBtn = document.getElementById('btnSyncCourtDocsDetail');
    if (topSyncBtn) {
      if (isOnbid) {
        topSyncBtn.textContent = '🔄 온비드 재산명세서·등기·지분 동기화';
        topSyncBtn.title = '온비드 공매재산명세서·등기권리목록·공유지분·실시간 상태를 즉시 동기화합니다';
        topSyncBtn.style.display = '';
      } else if (isBankruptcy) {
        topSyncBtn.style.display = 'none';
      } else {
        topSyncBtn.textContent = '📄 대법원 서류·사진 자동 가져오기';
        topSyncBtn.title = '대법원 법원경매정보에서 이 사건의 매각물건명세서·현황조사서·감정평가서와 현황사진을 즉시 자동 수집합니다';
        topSyncBtn.style.display = '';
      }
    }

    // Auto-trigger court docs & site photos fetch when a Court Auction item has 0 local docs & photos
    maybeAutoSyncCourtDocs(prop, { fromDetail: true });

    // Wire anchor smooth scroll & scrollspy
    const anchorNav = document.getElementById('detailAnchorNav');
    if (anchorNav) {
      anchorNav.addEventListener('click', (e) => {
        const link = e.target.closest('a[data-sec]');
        if (!link) return;
        e.preventDefault();
        const secEl = document.getElementById(link.dataset.sec);
        if (secEl) {
          secEl.scrollIntoView({ behavior: 'smooth', block: 'start' });
          anchorNav.querySelectorAll('a[data-sec]').forEach((a) => a.classList.toggle('active', a === link));
        }
      });
    }

    detachDetailScrollspy();
    const sectionIds = ['sec-basic', 'sec-signal', 'sec-status', 'sec-price', 'sec-region'];
    detailScrollHandler = () => {
      if (!state.detailOpen) return;
      let currentId = sectionIds[0];
      for (const id of sectionIds) {
        const sec = document.getElementById(id);
        if (sec && sec.getBoundingClientRect().top <= 130) {
          currentId = id;
        }
      }
      const nav = document.getElementById('detailAnchorNav');
      if (nav) {
        nav.querySelectorAll('a[data-sec]').forEach((a) => {
          a.classList.toggle('active', a.dataset.sec === currentId);
        });
      }
    };
    window.addEventListener('scroll', detailScrollHandler, { passive: true });

    // Copy buttons
    const btnCopyCase = document.getElementById('btnCopyCaseNo');
    if (btnCopyCase) {
      btnCopyCase.addEventListener('click', () => copyToClipboard(prop.case_number, '사건번호가'));
    }
    const btnCopyAddrHeader = document.getElementById('btnCopyAddressHeader');
    if (btnCopyAddrHeader) {
      btnCopyAddrHeader.addEventListener('click', () => copyToClipboard(addr, '주소가'));
    }

    // Right sidebar quick actions
    const btnShowOnMap = document.getElementById('btnDetailShowOnMap');
    if (btnShowOnMap) {
      btnShowOnMap.addEventListener('click', () => {
        switchTab('map', { focusPropId: prop.id });
      });
    }
    const btnPrint = document.getElementById('btnDetailPrint');
    if (btnPrint) {
      btnPrint.addEventListener('click', () => window.print());
    }
    const btnCopyAddr = document.getElementById('btnDetailCopyAddr');
    if (btnCopyAddr) {
      btnCopyAddr.addEventListener('click', () => copyToClipboard(addr, '주소가'));
    }
    const btnFav = document.getElementById('btnDetailFav');
    if (btnFav) {
      btnFav.addEventListener('click', () => toggleFavoriteProperty(prop.id));
    }

    // Sidebar Favorite Menus (star toggles + actions)
    const favMenuCard = document.getElementById('sidebarFavMenuCard');
    if (favMenuCard) {
      favMenuCard.addEventListener('click', (e) => {
        const starBtn = e.target.closest('button[data-star-id]');
        if (starBtn) {
          const isNowStarred = toggleStarredMenu(starBtn.dataset.starId);
          showToast(isNowStarred ? '즐겨찾는 메뉴에 추가되었습니다.' : '즐겨찾는 메뉴에서 해제되었습니다.', 'info');
          renderPropertyDetail(state.selectedDetail);
          return;
        }
        const actionBtn = e.target.closest('button[data-menu-action]');
        if (!actionBtn) return;
        const act = actionBtn.dataset.menuAction;
        if (act === 'scroll') {
          const targetEl = document.getElementById(actionBtn.dataset.menuTarget);
          if (targetEl) targetEl.scrollIntoView({ behavior: 'smooth', block: 'start' });
        } else if (act === 'open-lightbox') {
          openReportViewer(prop, { mode: 'photo', photoIndex: 0 });
        } else if (act === 'open-report-map') {
          openReportViewer(prop, { mode: 'map' });
        } else if (act === 'open-report-doc') {
          openReportViewer(prop, { mode: 'doc', docType: actionBtn.dataset.docType || '매각물건명세서' });
        } else if (act === 'show-map') {
          switchTab('map', { focusPropId: prop.id });
        } else if (act === 'copy-gpt') {
          copyToClipboard(buildAiPrompt(prop, 'ChatGPT'), 'ChatGPT 분석 프롬프트가');
        } else if (act === 'copy-claude') {
          copyToClipboard(buildAiPrompt(prop, 'Claude'), 'Claude 분석 프롬프트가');
        }
      });
    }

    // Detail Media Photo Lightbox Triggers & 1-click Photo/PDF Upload
    el.detailPageBody.querySelectorAll('[data-open-lightbox]').forEach((trigger) => {
      trigger.addEventListener('click', () => {
        const idx = Number(trigger.dataset.openLightbox || 0);
        openPhotoLightbox(prop, idx);
      });
    });

    const btnPhotoUpload = document.getElementById('btnDetailPhotoUpload');
    const photoFileInput = document.getElementById('detailPhotoFileInput');
    if (btnPhotoUpload && photoFileInput) {
      btnPhotoUpload.addEventListener('click', () => photoFileInput.click());
      photoFileInput.addEventListener('change', async () => {
        const file = photoFileInput.files && photoFileInput.files[0];
        if (!file) return;
        btnPhotoUpload.disabled = true;
        const origText = btnPhotoUpload.textContent;
        btnPhotoUpload.textContent = '사진 추출/업로드 중...';
        try {
          await handleUploadPropertyPhoto(prop.id, file);
        } finally {
          photoFileInput.value = '';
          if (document.body.contains(btnPhotoUpload)) {
            btnPhotoUpload.disabled = false;
            btnPhotoUpload.textContent = origText;
          }
        }
      });
    }

    // Checklist & Delete
    const checklistContainer = document.getElementById('checklistContainer');
    if (checklistContainer) {
      checklistContainer.addEventListener('change', handleChecklistToggle);
    }
    const btnDelete = document.getElementById('btnDeleteProperty');
    if (btnDelete) {
      btnDelete.addEventListener('click', () => handleDeleteProperty(prop.id, prop.case_number));
    }
  }

  /* ------------------------------------------------------------------------
     Feature C: Unified Madang-Style Report, Inline Map & PDF Viewer Modal
     ------------------------------------------------------------------------ */

  function findPropertyById(propId) {
    if (state.selectedDetail && state.selectedDetail.id === propId) {
      return state.selectedDetail;
    }
    return (
      (state.properties || []).find((p) => p.id === propId)
      || (state.redev && state.redev.items ? state.redev.items.find((p) => p.id === propId) : null)
      || null
    );
  }

  function destroyLightboxInlineMap() {
    if (state.lightbox.inlineMap) {
      try {
        state.lightbox.inlineMap.remove();
      } catch {
        // Ignore cleanup errors
      }
      state.lightbox.inlineMap = null;
    }
  }

  function openReportViewer(propOrId, opts = {}) {
    const prop = typeof propOrId === 'object' && propOrId !== null
      ? propOrId
      : findPropertyById(Number(propOrId));
    if (!prop) return;

    const mode = opts.mode || 'photo';
    const docType = opts.docType || '매각물건명세서';
    const rawPhotos = getPropertyPhotos(prop);
    const useAnalyzed = Boolean(globalThis.PhotoViewerEnhancer && prop.id && mode === 'photo');
    // When PhotoViewerEnhancer is active, don't flash raw broken/duplicate Onbid URLs while analyzing
    const initialPhotos = useAnalyzed ? [] : rawPhotos;
    const clampedIndex = initialPhotos.length > 0
      ? Math.max(0, Math.min(initialPhotos.length - 1, Number(opts.photoIndex) || 0))
      : 0;

    destroyLightboxInlineMap();

    state.lightbox = {
      open: true,
      mode,
      docType,
      docIndex: Number(opts.docIndex) || 0,
      propId: prop.id,
      prop,
      photos: initialPhotos,
      photoMeta: [],
      scenePhotos: [],
      mapPhotos: [],
      otherPhotos: [],
      activeCategoryTab: 'scene',
      showOtherPhotos: false,
      loadingAnalyzed: useAnalyzed,
      index: clampedIndex,
      zoom: 1.0,
      inlineMap: null,
    };

    el.photoLightbox.classList.remove('hidden');
    document.body.style.overflow = 'hidden';

    // Immediately clear any ghost caption badge or category tabs from previous property
    const prevCapSlot = document.getElementById('lightboxCaptionBadgeSlot');
    if (prevCapSlot) prevCapSlot.innerHTML = '';
    const prevCatSlot = document.getElementById('lightboxCategoryTabsSlot');
    if (prevCatSlot) prevCatSlot.innerHTML = '';

    renderLightbox();

    // Auto-trigger court docs & site photos fetch if a Court Auction item has 0 local docs & photos
    maybeAutoSyncCourtDocs(prop, { fromModal: true });

    if (useAnalyzed && el.lightboxEmptyState) {
      el.lightboxEmptyState.classList.remove('hidden');
      const tEl = el.lightboxEmptyState.querySelector('.lightbox-empty-title');
      const sEl = el.lightboxEmptyState.querySelector('.lightbox-empty-sub');
      if (tEl) tEl.textContent = '감정평가서 사진 추출 및 중복 제거 중...';
      if (sEl) sEl.textContent = '고화질 원본과 현장사진·위치도·지적개황도를 정리하고 있습니다.';
    }

    // Asynchronously load visually deduplicated + appraisal PDF extracted gallery
    if (globalThis.PhotoViewerEnhancer && prop.id) {
      globalThis.PhotoViewerEnhancer.fetchAnalyzedGallery(prop.id).then((gal) => {
        if (!state.lightbox.open || state.lightbox.propId !== prop.id) return;
        state.lightbox.loadingAnalyzed = false;
        const scene = Array.isArray(gal && gal.scene_photos) ? gal.scene_photos : [];
        const maps = Array.isArray(gal && gal.map_photos) ? gal.map_photos : [];
        const primary = Array.isArray(gal && gal.primary_photos)
          ? gal.primary_photos
          : [...scene, ...maps];
        const others = Array.isArray(gal && gal.other_photos) ? gal.other_photos : [];

        if (primary.length > 0 || scene.length > 0 || maps.length > 0) {
          state.lightbox.scenePhotos = scene;
          state.lightbox.mapPhotos = maps;
          state.lightbox.otherPhotos = others;
          state.lightbox.showOtherPhotos = false;

          let activeTab = 'scene';
          let activeList = scene;
          if (scene.length === 0 && maps.length > 0) {
            activeTab = 'map';
            activeList = maps;
          } else if (scene.length === 0 && maps.length === 0) {
            activeList = primary;
          }

          state.lightbox.activeCategoryTab = activeTab;
          state.lightbox.photoMeta = activeList;
          state.lightbox.photos = activeList.map((p) => p.url);
          state.lightbox.index = Math.min(Number(opts.photoIndex) || 0, Math.max(0, activeList.length - 1));
          // Sync verified deduplicated photo count onto the sidebar badge too
          if (state.lightbox.prop) {
            state.lightbox.prop.photos = primary.map((p) => p.url);
          }
          renderLightbox();
          if (typeof globalThis.PhotoViewerEnhancer.preloadNeighbors === 'function') {
            globalThis.PhotoViewerEnhancer.preloadNeighbors(state.lightbox.photos, state.lightbox.index);
          }
        } else if (rawPhotos.length > 0) {
          state.lightbox.photos = rawPhotos;
          renderLightbox();
        } else {
          state.lightbox.photos = [];
          state.lightbox.photoMeta = [];
          renderLightbox();
        }
      }).catch(() => {
        if (!state.lightbox.open || state.lightbox.propId !== prop.id) return;
        state.lightbox.loadingAnalyzed = false;
        state.lightbox.photos = rawPhotos.length > 0 ? rawPhotos : [];
        state.lightbox.photoMeta = [];
        renderLightbox();
      });
    }
  }

  function openPhotoLightbox(propOrId, startIndex = 0) {
    openReportViewer(propOrId, { mode: 'photo', photoIndex: startIndex });
  }

  function closePhotoLightbox() {
    if (!state.lightbox.open) return;
    destroyLightboxInlineMap();
    state.lightbox.open = false;
    const capSlot = document.getElementById('lightboxCaptionBadgeSlot');
    if (capSlot) capSlot.innerHTML = '';
    const catSlot = document.getElementById('lightboxCategoryTabsSlot');
    if (catSlot) catSlot.innerHTML = '';
    el.lightboxPdfFrame.src = 'about:blank';
    if (el.lightboxPdfCanvasWrap) {
      el.lightboxPdfCanvasWrap.innerHTML = '';
      el.lightboxPdfCanvasWrap.classList.add('hidden');
    }
    el.photoLightbox.classList.add('hidden');
    document.body.style.overflow = '';
  }

  function setReportViewerMode(mode, docType = null) {
    if (!state.lightbox.open) return;
    if (state.lightbox.mode === 'map' && mode !== 'map') {
      destroyLightboxInlineMap();
    }
    state.lightbox.mode = mode;
    if (mode === 'doc' && docType) {
      if (state.lightbox.docType !== docType) {
        state.lightbox.docIndex = 0;
      }
      state.lightbox.docType = docType;
    }
    renderLightbox();
  }

  function setLightboxIndex(nextIdx) {
    const total = state.lightbox.photos.length;
    if (total === 0) return;
    const wrapped = ((nextIdx % total) + total) % total;
    state.lightbox.index = wrapped;
    state.lightbox.zoom = 1.0;
    renderLightboxStageOnly();
    if (
      globalThis.PhotoViewerEnhancer
      && typeof globalThis.PhotoViewerEnhancer.preloadNeighbors === 'function'
    ) {
      globalThis.PhotoViewerEnhancer.preloadNeighbors(state.lightbox.photos, wrapped);
    }
  }

  function setLightboxZoom(nextZoom) {
    const clamped = Math.max(0.5, Math.min(3.0, Math.round(nextZoom * 100) / 100));
    state.lightbox.zoom = clamped;
    el.lightboxMainImg.style.transform = `scale(${clamped})`;
    el.lightboxZoomPct.textContent = `${Math.round(clamped * 100)}%`;
  }

  function renderLightboxStageOnly() {
    const { prop, photos, index, zoom } = state.lightbox;
    const total = photos.length;

    if (total > 0) {
      const safeIdx = Math.max(0, Math.min(total - 1, index));
      state.lightbox.index = safeIdx;
      el.lightboxCounter.textContent = `${safeIdx + 1} / ${total}`;
      const rawPhotoUrl = String(photos[safeIdx] || '');
      const fullResUrl = rawPhotoUrl.replace(/[&?]downloadImageKind=THNL_NM/gi, '');
      el.lightboxMainImg.referrerPolicy = 'no-referrer';
      el.lightboxMainImg.onerror = () => {
        if (el.lightboxMainImg.src !== rawPhotoUrl) {
          el.lightboxMainImg.onerror = null;
          el.lightboxMainImg.src = rawPhotoUrl;
        }
      };
      el.lightboxMainImg.src = fullResUrl;
      el.lightboxMainImg.alt = `${(prop && (prop.title || prop.address)) || '물건'} 사진 ${safeIdx + 1}`;
      el.lightboxMainImg.style.transform = `scale(${zoom})`;
      el.lightboxMainImg.classList.remove('hidden');
      el.lightboxEmptyState.classList.add('hidden');
      el.lightboxZoomBar.classList.remove('hidden');
      el.btnLightboxPrev.disabled = total <= 1;
      el.btnLightboxNext.disabled = total <= 1;
      el.lightboxZoomPct.textContent = `${Math.round(zoom * 100)}%`;

      // Render source caption badge (e.g., 감정평가서1 · 사진용지 p.22)
      let capSlot = document.getElementById('lightboxCaptionBadgeSlot');
      if (!capSlot && el.lightboxViewport) {
        capSlot = document.createElement('div');
        capSlot.id = 'lightboxCaptionBadgeSlot';
        capSlot.style.cssText = 'position:absolute;top:12px;left:12px;z-index:20;pointer-events:none;';
        el.lightboxViewport.appendChild(capSlot);
      }
      if (capSlot) {
        const metaItem = Array.isArray(state.lightbox.photoMeta) ? state.lightbox.photoMeta[safeIdx] : null;
        capSlot.innerHTML = (metaItem && globalThis.PhotoViewerEnhancer)
          ? globalThis.PhotoViewerEnhancer.renderCaptionBadge(metaItem)
          : '';
      }
    } else {
      el.lightboxCounter.textContent = '0 / 0';
      el.lightboxMainImg.classList.add('hidden');
      el.lightboxEmptyState.classList.remove('hidden');
      el.lightboxEmptySvg.innerHTML = renderPropertySvg(prop && prop.property_type);
      el.lightboxZoomBar.classList.add('hidden');
      el.btnLightboxPrev.disabled = true;
      el.btnLightboxNext.disabled = true;
      const capSlot = document.getElementById('lightboxCaptionBadgeSlot');
      if (capSlot) capSlot.innerHTML = '';
      if (!state.lightbox.loadingAnalyzed && el.lightboxEmptyState) {
        const tEl = el.lightboxEmptyState.querySelector('.lightbox-empty-title');
        const sEl = el.lightboxEmptyState.querySelector('.lightbox-empty-sub');
        if (tEl) tEl.textContent = '등록된 사진이 없습니다';
        if (sEl) sEl.textContent = '이 물건에는 아직 수집된 현장사진·도면이 없습니다.';
      }
    }

    // Update active ring on thumbnail strip
    el.lightboxThumbStrip.querySelectorAll('.lightbox-thumb-item[data-lb-idx]').forEach((btn) => {
      const isAct = Number(btn.dataset.lbIdx) === state.lightbox.index;
      btn.classList.toggle('active', isAct);
      btn.setAttribute('aria-selected', String(isAct));
      if (isAct) {
        btn.scrollIntoView({ behavior: 'smooth', inline: 'nearest', block: 'nearest' });
      }
    });
  }

  function getNearbyPropertiesForModal(prop) {
    const [sLat, sLng] = getItemCoords(prop);
    return (state.properties || [])
      .filter((item) => item && item.id !== prop.id)
      .map((item) => {
        const [lat, lng] = getItemCoords(item);
        const dLat = lat - sLat;
        const dLng = lng - sLng;
        const distKm = Math.sqrt((dLat * 111) ** 2 + (dLng * 88) ** 2);
        return { item, lat, lng, distKm };
      })
      .sort((a, b) => a.distKm - b.distKm)
      .slice(0, 30);
  }

  function renderLightboxInlineMap(prop) {
    const container = el.lightboxInlineMapCanvas;
    if (!container || !prop) return;
    destroyLightboxInlineMap();
    container.innerHTML = '';

    const [sLat, sLng] = getItemCoords(prop);
    const nearby = getNearbyPropertiesForModal(prop);
    el.lightboxCounter.textContent = `지도 · 인근 ${nearby.length}건`;
    el.lightboxMapMeta.textContent = `${prop.address || prop.title || '본건'} · 인근 진행물건 ${nearby.length}건`;

    if (window.L) {
      try {
        const map = window.L.map(container, {
          center: [sLat, sLng],
          zoom: 13,
          zoomControl: true,
        });
        addKoreanBaseTileLayer(map, { showCadastralWms: false });

        // Nearby property pins
        for (const entry of nearby) {
          const { item, lat, lng, distKm } = entry;
          const icon = window.L.divIcon({
            className: 'madang-pin-wrapper',
            html: buildMadangPinHtml(item, false),
            iconSize: [104, 64],
            iconAnchor: [52, 64],
          });
          const marker = window.L.marker([lat, lng], { icon }).addTo(map);
          const distLabel = distKm < 1 ? `${Math.round(distKm * 1000)}m` : `${distKm.toFixed(1)}km`;
          marker.bindPopup(`
            <div style="min-width:190px; font-family:var(--font-sans);">
              <div style="font-size:11px; color:#64748b; font-weight:700; margin-bottom:2px;">
                ${escapeHtml(item.case_number || '')} · 약 ${escapeHtml(distLabel)}
              </div>
              <div style="font-size:12.5px; font-weight:800; color:#0f172a; margin-bottom:4px;">
                ${escapeHtml(item.address || item.title || '주소 미기재')}
              </div>
              <div style="font-size:12px; font-weight:800; color:#2563eb; margin-bottom:6px;">
                최저 ${escapeHtml(formatKRW(item.min_price))} (${escapeHtml(item.signal_grade || 'C')}등급)
              </div>
              <button type="button" class="btn btn-primary btn-sm" style="width:100%;" data-modal-map-jump="${item.id}">
                이 물건 상세보기 →
              </button>
            </div>
          `);
        }

        // Prominent blue 본건 marker on top
        const subjectIcon = window.L.divIcon({
          className: 'madang-pin-wrapper',
          html: `
            <div class="lb-subject-pin">
              <div class="lb-subject-pin-pill">
                <span>본건</span>
                <span>${escapeHtml(formatKRWShort(prop.min_price))}</span>
              </div>
              <div class="lb-subject-pin-tip"></div>
            </div>
          `,
          iconSize: [120, 42],
          iconAnchor: [60, 42],
        });
        window.L.marker([sLat, sLng], { icon: subjectIcon, zIndexOffset: 1000 })
          .addTo(map)
          .bindPopup(`
            <div style="min-width:190px; font-family:var(--font-sans);">
              <div style="font-size:11px; color:#2563eb; font-weight:800;">● 본건 (${escapeHtml(prop.case_number || '')})</div>
              <div style="font-size:12.5px; font-weight:800; color:#0f172a; margin:3px 0;">
                ${escapeHtml(prop.address || prop.title || '')}
              </div>
              <div style="font-size:12px; font-weight:700; color:#334155;">
                최저 ${escapeHtml(formatKRW(prop.min_price))}
              </div>
            </div>
          `);

        state.lightbox.inlineMap = map;
        setTimeout(() => {
          if (state.lightbox.inlineMap === map) {
            map.invalidateSize();
          }
        }, 90);
        return;
      } catch {
        // Fallback to offline SVG below
      }
    }

    // Offline SVG fallback centered on 본건 with relative nearby markers
    const nearbyPinsHtml = nearby.slice(0, 12).map(({ item, lat, lng }) => {
      const dx = (lng - sLng) * 180;
      const dy = (sLat - lat) * 220;
      const xPct = Math.max(10, Math.min(90, 50 + dx));
      const yPct = Math.max(16, Math.min(88, 50 + dy));
      return `
        <div class="lb-offline-pin-anchor" style="left:${xPct.toFixed(1)}%; top:${yPct.toFixed(1)}%; z-index:10;" data-modal-map-jump="${item.id}" title="${escapeHtml(item.address || item.title || '')}">
          ${buildMadangPinHtml(item, false)}
        </div>
      `;
    }).join('');

    container.innerHTML = `
      <div class="lb-offline-map-wrap">
        <svg class="lb-offline-map-svg" viewBox="0 0 800 520" preserveAspectRatio="none" xmlns="http://www.w3.org/2000/svg">
          <defs>
            <pattern id="lbGeoGrid" width="64" height="64" patternUnits="userSpaceOnUse">
              <path d="M 64 0 L 0 0 0 64" fill="none" stroke="#cbd5e1" stroke-width="0.9" opacity="0.7"/>
            </pattern>
          </defs>
          <rect width="800" height="520" fill="#e8f2fc"/>
          <rect width="800" height="520" fill="url(#lbGeoGrid)"/>
          <circle cx="400" cy="260" r="90" fill="#2563eb" opacity="0.06" stroke="#93c5fd" stroke-dasharray="6 4"/>
          <circle cx="400" cy="260" r="185" fill="none" stroke="#bfdbfe" stroke-dasharray="6 4"/>
        </svg>
        <div class="lb-offline-pins">
          ${nearbyPinsHtml}
          <div class="lb-offline-pin-anchor" style="left:50%; top:50%; z-index:30;">
            <div class="lb-subject-pin">
              <div class="lb-subject-pin-pill">
                <span>본건</span>
                <span>${escapeHtml(formatKRWShort(prop.min_price))}</span>
              </div>
              <div class="lb-subject-pin-tip"></div>
            </div>
          </div>
        </div>
      </div>
    `;
  }

  function renderLightboxDocViewer(prop, docType) {
    if (!prop) return;
    const docs = getDocsByType(prop, docType);
    el.lightboxDocTypeBadge.textContent = docType;
    el.lightboxCounter.textContent = docs.length > 0
      ? `${docType} · ${docs.length}건`
      : `${docType} · 미등록`;

    if (docs.length > 0) {
      const safeIdx = Math.max(0, Math.min(docs.length - 1, state.lightbox.docIndex || 0));
      state.lightbox.docIndex = safeIdx;
      const activeDoc = docs[safeIdx];

      if (docs.length > 1) {
        el.lightboxDocSelect.innerHTML = docs.map((d, i) => (
          `<option value="${i}" ${i === safeIdx ? 'selected' : ''}>${escapeHtml(d.filename || `${docType} #${i + 1}`)}</option>`
        )).join('');
        el.lightboxDocSelect.classList.remove('hidden');
        el.lightboxDocFilename.classList.add('hidden');
      } else {
        el.lightboxDocSelect.classList.add('hidden');
        el.lightboxDocFilename.textContent = activeDoc.filename || `${docType}.pdf`;
        el.lightboxDocFilename.classList.remove('hidden');
      }

      el.btnLightboxDocNewTab.href = activeDoc.url;
      el.btnLightboxDocNewTab.classList.remove('hidden');
      el.btnLightboxDocDownload.href = activeDoc.url;
      el.btnLightboxDocDownload.setAttribute('download', activeDoc.filename || `${docType}.pdf`);
      el.btnLightboxDocDownload.classList.remove('hidden');

      const rawDocUrl = String(activeDoc.url || '').trim();
      let safeDocUrl = rawDocUrl;
      try {
        safeDocUrl = encodeURI(decodeURI(rawDocUrl));
      } catch {
        safeDocUrl = encodeURI(rawDocUrl);
      }
      const cacheVer = encodeURIComponent(String(activeDoc.uploaded_at || Date.now()));
      const bustUrl = safeDocUrl
        ? `${safeDocUrl}${safeDocUrl.includes('?') ? '&' : '?'}v=${cacheVer}`
        : '';

      const rawCase = String((prop && prop.case_number) || '').trim();
      const caseMatch = rawCase.match(/\d{4}[가-힣]+\d+/);
      const caseToken = caseMatch ? caseMatch[0] : rawCase.replace(/[^0-9A-Za-z가-힣_-]+/g, '_').replace(/^_+|_+$/g, '');
      const baseType = String(docType || '문서').replace(/[^0-9A-Za-z가-힣_-]+/g, '') || '문서';
      const origName = String(activeDoc.filename || `${baseType}.pdf`);
      const extMatch = origName.match(/(\.[A-Za-z0-9]{2,5})$/);
      const ext = extMatch ? extMatch[1] : '.pdf';
      const downloadFilename = (caseToken && !origName.includes(caseToken))
        ? `${baseType}_${caseToken}${ext}`
        : origName;

      el.btnLightboxDocNewTab.href = safeDocUrl || '#';
      el.btnLightboxDocDownload.href = safeDocUrl || '#';
      el.btnLightboxDocDownload.setAttribute('download', downloadFilename);

      const isPdf = String(activeDoc.url || activeDoc.filename || '').toLowerCase().endsWith('.pdf');
      const embedUrl = isPdf
        ? `${bustUrl}#toolbar=1&navpanes=0&view=FitH`
        : bustUrl;

      el.lightboxDocEmpty.classList.add('hidden');

      const showIframeFallback = () => {
        if (el.lightboxPdfCanvasWrap) {
          el.lightboxPdfCanvasWrap.innerHTML = '';
          el.lightboxPdfCanvasWrap.classList.add('hidden');
        }
        el.lightboxPdfFrame.title = activeDoc.filename || docType;
        el.lightboxPdfFrame.setAttribute('src', 'about:blank');
        setTimeout(() => {
          el.lightboxPdfFrame.setAttribute('src', embedUrl);
        }, 0);
        el.lightboxPdfFrame.classList.remove('hidden');
      };

      // Desktop PC: open raw native PDF directly in browser iframe (with fixed URL encoding & cache-busting)
      // Mobile (iOS/Android): auto-use PDF.js canvas viewer since mobile browsers cannot render PDF inside <iframe>
      const isMobileUa = /Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent || '');
      if (isPdf && isMobileUa && el.lightboxPdfCanvasWrap && typeof window.pdfjsLib !== 'undefined') {
        const renderSeq = (state._pdfRenderSeq = (state._pdfRenderSeq || 0) + 1);
        el.lightboxPdfFrame.setAttribute('src', 'about:blank');
        el.lightboxPdfFrame.classList.add('hidden');
        el.lightboxPdfCanvasWrap.classList.remove('hidden');
        el.lightboxPdfCanvasWrap.innerHTML = '<div class="pdf-canvas-loading">📄 PDF 문서를 불러오는 중입니다...</div>';

        try {
          if (window.pdfjsLib.GlobalWorkerOptions && !window.pdfjsLib.GlobalWorkerOptions.workerSrc) {
            window.pdfjsLib.GlobalWorkerOptions.workerSrc =
              'https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js';
          }
          const loadingTask = window.pdfjsLib.getDocument({
            url: bustUrl,
            cMapUrl: 'https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/cmaps/',
            cMapPacked: true,
          });
          loadingTask.promise
            .then(async (pdfDoc) => {
              if (renderSeq !== state._pdfRenderSeq || !el.lightboxPdfCanvasWrap) return;
              const numPages = pdfDoc.numPages || 0;
              if (!numPages) {
                showIframeFallback();
                return;
              }
              el.lightboxPdfCanvasWrap.innerHTML = '';
              const maxPages = Math.min(numPages, 30);
              const wrapWidth = Math.max(300, Math.min(920, (el.lightboxPdfCanvasWrap.clientWidth || 780) - 28));
              const dpr = Math.min(window.devicePixelRatio || 1, 2);

              for (let pageNo = 1; pageNo <= maxPages; pageNo += 1) {
                if (renderSeq !== state._pdfRenderSeq) return;
                const page = await pdfDoc.getPage(pageNo);
                const baseVp = page.getViewport({ scale: 1.0 });
                const fitScale = wrapWidth / (baseVp.width || 600);
                const vp = page.getViewport({ scale: fitScale * dpr });

                const pageCard = document.createElement('div');
                pageCard.className = 'pdf-canvas-page';
                const badge = document.createElement('div');
                badge.className = 'pdf-canvas-badge';
                badge.textContent = `${pageNo} / ${numPages} 쪽`;

                const canvas = document.createElement('canvas');
                canvas.width = Math.floor(vp.width);
                canvas.height = Math.floor(vp.height);
                canvas.style.width = `${Math.floor(vp.width / dpr)}px`;
                canvas.style.height = `${Math.floor(vp.height / dpr)}px`;

                pageCard.appendChild(badge);
                pageCard.appendChild(canvas);
                el.lightboxPdfCanvasWrap.appendChild(pageCard);

                const ctx2d = canvas.getContext('2d');
                if (ctx2d) {
                  await page.render({ canvasContext: ctx2d, viewport: vp }).promise;
                }
              }
              if (numPages > maxPages) {
                const moreNote = document.createElement('div');
                moreNote.className = 'pdf-canvas-more';
                moreNote.innerHTML = `총 ${numPages}쪽 중 ${maxPages}쪽까지 표시했습니다. 전체 페이지는 상단 <strong>새창 열기</strong> 또는 <strong>다운로드</strong>로 확인하세요.`;
                el.lightboxPdfCanvasWrap.appendChild(moreNote);
              }
            })
            .catch(() => {
              if (renderSeq !== state._pdfRenderSeq) return;
              showIframeFallback();
            });
        } catch {
          showIframeFallback();
        }
        return;
      }

      showIframeFallback();
      return;
    }

    // No PDF attached yet for this docType
    el.lightboxDocSelect.classList.add('hidden');
    el.lightboxDocFilename.textContent = '등록된 PDF 없음';
    el.lightboxDocFilename.classList.remove('hidden');
    el.btnLightboxDocNewTab.classList.add('hidden');
    el.btnLightboxDocDownload.classList.add('hidden');
    el.lightboxPdfFrame.setAttribute('src', 'about:blank');
    el.lightboxPdfFrame.classList.add('hidden');
    if (el.lightboxPdfCanvasWrap) {
      el.lightboxPdfCanvasWrap.innerHTML = '';
      el.lightboxPdfCanvasWrap.classList.add('hidden');
    }
    el.lightboxDocEmpty.classList.remove('hidden');

    el.lightboxDocEmptyTitle.textContent = `${docType} PDF가 아직 등록되지 않았습니다`;
    el.lightboxDocEmptyDesc.textContent = `${docType} PDF를 올리면 이 화면에서 바로 보고 내부 사진도 자동 추출됩니다.`;
    el.btnLightboxDocEmptyUpload.textContent = `+ ${docType} PDF 올리기`;

    // Honest 7-day statutory publication notice for 매각물건명세서
    const isCourtPropForNotice = String(prop.source || '').includes('대법원') || String(prop.case_number || '').includes('타경');
    if (isCourtPropForNotice && docType === '매각물건명세서' && prop.sale_date && /^\d{4}-\d{2}-\d{2}$/.test(String(prop.sale_date))) {
      const saleDt = new Date(`${prop.sale_date}T00:00:00`);
      const nowDt = new Date();
      nowDt.setHours(0, 0, 0, 0);
      const diffDays = Math.ceil((saleDt.getTime() - nowDt.getTime()) / 86400000);
      if (diffDays > 7) {
        const openDt = new Date(saleDt.getTime() - 7 * 86400000);
        const y = openDt.getFullYear();
        const m = String(openDt.getMonth() + 1).padStart(2, '0');
        const d = String(openDt.getDate()).padStart(2, '0');
        const openStr = `${y}-${m}-${d}`;
        el.lightboxDocFilename.textContent = `매각기일 7일 전(${openStr}) 법원 공개 예정`;
        el.lightboxDocEmptyTitle.textContent = `매각기일 7일 전(${openStr}) 법원 공개 예정`;
        el.lightboxDocEmptyDesc.textContent = `대한민국 법원 규정상 매각물건명세서는 매각기일(${prop.sale_date}) 7일 전부터 대법원 경매정보에 게시됩니다. 공개일 이후 다시 열면 자동으로 PDF가 저장됩니다.`;
      }
    }

    // Direct Court Auction / Appraisal Viewer link for 감정평가서 (Referer-safe!)
    const directLinkBtn = document.getElementById('btnLightboxDocDirectLink');
    if (directLinkBtn) {
      let courtMeta = {};
      try {
        courtMeta = typeof prop.court_meta_json === 'string'
          ? JSON.parse(prop.court_meta_json || '{}')
          : (prop.court_meta_json || {});
      } catch {
        courtMeta = {};
      }
      const isCourtProp = isCourtPropForNotice;
      // Note: ca.kapanet.or.kr returns HTTP 403 when opened directly without courtauction Referer;
      // route to official courtauction.go.kr search page so user never hits a 403 error!
      const courtPortalUrl = 'https://www.courtauction.go.kr/pgj/index.on?w2xPath=/pgj/ui/pgj100/PGJ151F00.xml';
      if (isCourtProp && docType === '감정평가서') {
        directLinkBtn.href = courtPortalUrl;
        directLinkBtn.textContent = '📄 대법원 경매정보에서 감정평가서 원문 보기 ↗';
        directLinkBtn.classList.remove('hidden');
        el.lightboxDocEmptyDesc.textContent = '한국감정평가사협회 보안 뷰어(ca.kapanet.or.kr)가 자동 조회를 차단하고 있습니다. 아래 버튼으로 대법원 경매정보에서 감정평가서를 열어 다운로드(저장)만 하시면, 앱이 2초 안에 자동 감지해 이 물건에 PDF 등록 + 현장사진 추출까지 자동 완료합니다!';
      } else {
        directLinkBtn.classList.add('hidden');
      }
    }

    // If auto-sync is currently running for this property, show friendly live loading text
    if (state._autoCourtDocInFlight && state._autoCourtDocInFlight.has(prop.id)) {
      el.lightboxDocEmptyTitle.textContent = '대법원 서류·사진을 자동으로 불러오는 중...';
      el.lightboxDocEmptyDesc.textContent = '현황조사서·매각물건명세서·현황사진 및 감정평가서 링크를 자동 수집하고 있습니다 (약 10~15초 소요).';
    }

    const showRawPreview = Boolean(prop.raw_text && String(prop.raw_text).trim())
      && (docType === '매각물건명세서' || docType === '현황조사서');
      const isProTool = REPORT_TOOL_TYPES.some((t) => t.key === docType);
      if (docType === '전입세대열람원') {
        el.lightboxDocEmptyTitle.textContent = '전입세대열람원 (주민센터 발급 서류)';
        el.lightboxDocEmptyDesc.textContent = '전입세대열람원은 이해관계인(입찰자)이 주민센터에서 직접 열람·발급하는 서류입니다. 스캔 PDF를 올리면 OCR로 임차인 전입내역을 자동 분석합니다.';
      } else if (docType === '세대평면도') {
        const naverLand = getExternalPortalLinks(prop).naverLand || 'https://new.land.naver.com/';
        directLinkBtn.href = naverLand;
        directLinkBtn.textContent = '🏠 네이버 부동산에서 단지·평면도 보기 ↗';
        directLinkBtn.classList.remove('hidden');
        el.lightboxDocEmptyTitle.textContent = '세대평면도 (도면 업로드 / 네이버 부동산 연동)';
        el.lightboxDocEmptyDesc.textContent = '평면도 PDF를 올리거나 아래 버튼으로 네이버 부동산 단지·평면도를 바로 확인하실 수 있습니다.';
      }

      if (isProTool || docType === '매각기일공고문') {
        if (el.lightboxDocDropzone) el.lightboxDocDropzone.classList.add('hidden');
        el.lightboxDocRawTitle.textContent = docType === '매각기일공고문'
          ? '📜 매각기일공고문 (대법원 공고 요약)'
          : `📊 ${docType} (실시간 시뮬레이터)`;
        el.lightboxDocRawText.innerHTML = '<div style="padding:16px;color:#475569;">실제 DB 통계 및 물건 데이터를 불러오는 중...</div>';
        el.lightboxDocRawWrap.classList.remove('hidden');
        const targetPid = prop.id;
        apiFetch(`/api/properties/${targetPid}/analytics`)
          .then((an) => {
            if (!state.lightbox.open || state.lightbox.propId !== targetPid || state.lightbox.docType !== docType) return;
            if (!an || !an.ok) {
              el.lightboxDocRawText.textContent = '분석 데이터를 불러오지 못했습니다.';
              return;
            }
            const fmtWon = (v) => `${Math.round(Number(v || 0)).toLocaleString('ko-KR')}원`;

            if (docType === '매각기일공고문') {
              const ns = an.notice_summary || {};
              el.lightboxDocRawText.innerHTML = `
                <div style="background:#fff;border:1px solid #cbd5e1;border-radius:10px;padding:16px;">
                  <div style="font-size:15px;font-weight:800;color:#0f172a;border-bottom:2px solid #1e3a8a;padding-bottom:8px;margin-bottom:12px;">
                    매각기일공고문 — ${escapeHtml(ns.case_number || '-')}
                  </div>
                  <table style="width:100%;border-collapse:collapse;font-size:12.5px;margin-bottom:12px;">
                    <tr>
                      <th style="width:20%;background:#f8fafc;border:1px solid #e2e8f0;padding:7px 9px;text-align:left;">관할법원</th>
                      <td style="width:30%;border:1px solid #e2e8f0;padding:7px 9px;">${escapeHtml(ns.court_name || '-')}</td>
                      <th style="width:20%;background:#f8fafc;border:1px solid #e2e8f0;padding:7px 9px;text-align:left;">매각기일</th>
                      <td style="width:30%;border:1px solid #e2e8f0;padding:7px 9px;"><strong>${escapeHtml(ns.sale_date || '-')}</strong></td>
                    </tr>
                    <tr>
                      <th style="background:#f8fafc;border:1px solid #e2e8f0;padding:7px 9px;text-align:left;">감정평가액</th>
                      <td style="border:1px solid #e2e8f0;padding:7px 9px;">${fmtWon(ns.appraisal_price)}</td>
                      <th style="background:#f8fafc;border:1px solid #e2e8f0;padding:7px 9px;text-align:left;">최저매각가격</th>
                      <td style="border:1px solid #e2e8f0;padding:7px 9px;"><strong>${fmtWon(ns.min_price)}</strong> (유찰 ${ns.fail_count || 0}회)</td>
                    </tr>
                    <tr>
                      <th style="background:#f8fafc;border:1px solid #e2e8f0;padding:7px 9px;text-align:left;">입찰보증금 (${ns.deposit_rate || 10}%)</th>
                      <td style="border:1px solid #e2e8f0;padding:7px 9px;color:#b91c1c;font-weight:700;">${fmtWon(ns.deposit_amount)}</td>
                      <th style="background:#f8fafc;border:1px solid #e2e8f0;padding:7px 9px;text-align:left;">물건종류</th>
                      <td style="border:1px solid #e2e8f0;padding:7px 9px;">${escapeHtml(ns.property_type || '-')}</td>
                    </tr>
                    <tr>
                      <th style="background:#f8fafc;border:1px solid #e2e8f0;padding:7px 9px;text-align:left;">소재지</th>
                      <td colspan="3" style="border:1px solid #e2e8f0;padding:7px 9px;">${escapeHtml(ns.address || '-')}</td>
                    </tr>
                  </table>
                  <div style="font-size:12px;color:#334155;white-space:pre-wrap;background:#f8fafc;padding:10px 12px;border-radius:8px;border:1px solid #e2e8f0;max-height:260px;overflow-y:auto;">${escapeHtml(ns.raw_excerpt || '상세 공고 원문 없음')}</div>
                </div>
              `;
              return;
            }

            if (docType === '입찰가분석') {
              const ba = an.bid_analysis || {};
              const tiers = ba.tiers || [];
              el.lightboxDocRawText.innerHTML = `
                <div style="background:#fff;border:1px solid #cbd5e1;border-radius:10px;padding:16px;">
                  <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:12px;">
                    <strong style="font-size:15px;color:#0f172a;">🎯 인근 실제 낙찰가율 기반 3단계 입찰가 분석</strong>
                    <span style="font-size:11.5px;background:#eff6ff;color:#1d4ed8;padding:3px 9px;border-radius:999px;font-weight:700;">기준: ${escapeHtml(ba.scope || '-')} (${ba.sample_count || 0}건)</span>
                  </div>
                  <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:8px;margin-bottom:14px;">
                    <div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:10px;">
                      <div style="font-size:11px;color:#64748b;">감정가</div>
                      <div style="font-size:14px;font-weight:800;color:#0f172a;">${fmtWon(ba.appraisal_price)}</div>
                    </div>
                    <div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:10px;">
                      <div style="font-size:11px;color:#64748b;">현재 최저가</div>
                      <div style="font-size:14px;font-weight:800;color:#1d4ed8;">${fmtWon(ba.min_price)}</div>
                    </div>
                    <div style="background:#f0fdf4;border:1px solid #bbf7d0;border-radius:8px;padding:10px;">
                      <div style="font-size:11px;color:#166534;">인근 평균 / 중위 낙찰가율</div>
                      <div style="font-size:14px;font-weight:800;color:#047857;">${ba.avg_win_rate || 0}% / ${ba.median_win_rate || 0}%</div>
                    </div>
                  </div>
                  <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px;">
                    ${tiers.map((t, idx) => {
                      const border = idx === 0 ? '#10b981' : (idx === 1 ? '#2563eb' : '#f59e0b');
                      return `
                        <div style="border:1.5px solid ${border};border-radius:10px;padding:12px;background:#fff;">
                          <div style="font-size:12px;font-weight:800;color:${border};margin-bottom:4px;">${escapeHtml(t.label)}</div>
                          <div style="font-size:16px;font-weight:900;color:#0f172a;">${fmtWon(t.price)}</div>
                          <div style="font-size:11.5px;color:#475569;margin-top:4px;">감정가 대비 <strong>${t.rate_pct}%</strong> · 보증금 ${fmtWon(t.deposit)}</div>
                        </div>
                      `;
                    }).join('')}
                  </div>
                </div>
              `;
              return;
            }

            if (docType === '조회수분석') {
              const va = an.view_analysis || {};
              const heatColors = { low: ['#ecfdf5','#047857'], normal: ['#eff6ff','#1d4ed8'], high: ['#fffbeb','#b45309'], hot: ['#fef2f2','#b91c1c'] };
              const [hbg, hfg] = heatColors[va.heat_level] || heatColors.normal;
              const maxBar = Math.max(1, va.views || 0, va.peer_avg_views || 0, va.peer_max_views || 1);
              const myW = Math.min(100, Math.round(((va.views || 0) / maxBar) * 100));
              const avgW = Math.min(100, Math.round(((va.peer_avg_views || 0) / maxBar) * 100));
              el.lightboxDocRawText.innerHTML = `
                <div style="background:#fff;border:1px solid #cbd5e1;border-radius:10px;padding:16px;">
                  <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:14px;">
                    <strong style="font-size:15px;color:#0f172a;">👀 조회수 · 입찰 경쟁 과열도 분석</strong>
                    <span style="background:${hbg};color:${hfg};padding:4px 10px;border-radius:999px;font-size:12px;font-weight:800;">${escapeHtml(va.heat_label || '-')}</span>
                  </div>
                  <div style="font-size:12.5px;color:#475569;margin-bottom:12px;">비교군: <strong>${escapeHtml(va.peer_scope || '-')}</strong> 진행중 물건 ${Number(va.peer_count || 0).toLocaleString()}건 중 상위 <strong>${Math.max(1, Math.round(100 - (va.percentile || 0)))}%</strong></div>
                  <div style="display:flex;flex-direction:column;gap:10px;">
                    <div>
                      <div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:4px;"><span>이 물건 조회수</span><strong>${va.views || 0}회</strong></div>
                      <div style="height:10px;background:#e2e8f0;border-radius:999px;overflow:hidden;"><div style="width:${Math.max(6, myW)}%;height:100%;background:#2563eb;"></div></div>
                    </div>
                    <div>
                      <div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:4px;"><span>같은 지역·유형 평균 조회수</span><strong>${va.peer_avg_views || 0}회</strong></div>
                      <div style="height:10px;background:#e2e8f0;border-radius:999px;overflow:hidden;"><div style="width:${Math.max(6, avgW)}%;height:100%;background:#64748b;"></div></div>
                    </div>
                  </div>
                </div>
              `;
              return;
            }

            if (docType === '수익률분석') {
              const defBid = (an.dividend_seed && an.dividend_seed.default_bid) || prop.min_price || prop.appraisal_price || 100000000;
              const defSell = Math.round((prop.appraisal_price || defBid * 1.2) * 0.95);
              const defTax = an.tax_rate_default || 4.6;
              el.lightboxDocRawText.innerHTML = `
                <div style="background:#fff;border:1px solid #cbd5e1;border-radius:10px;padding:16px;">
                  <div style="font-weight:800;font-size:15px;color:#0f172a;margin-bottom:12px;">💰 실시간 수익률 시뮬레이터 (숫자를 바꾸면 즉시 재계산)</div>
                  <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(165px,1fr));gap:8px;margin-bottom:14px;font-size:12px;">
                    <label>예상 낙찰가(원)<input id="roiBid" type="number" step="1000000" value="${defBid}" style="width:100%;padding:6px;border:1px solid #cbd5e1;border-radius:6px;margin-top:3px;" /></label>
                    <label>예상 매도가(원)<input id="roiSell" type="number" step="1000000" value="${defSell}" style="width:100%;padding:6px;border:1px solid #cbd5e1;border-radius:6px;margin-top:3px;" /></label>
                    <label>취득세율(%)<input id="roiTax" type="number" step="0.1" value="${defTax}" style="width:100%;padding:6px;border:1px solid #cbd5e1;border-radius:6px;margin-top:3px;" /></label>
                    <label>명도·수리·부대비(원)<input id="roiCost" type="number" step="500000" value="5000000" style="width:100%;padding:6px;border:1px solid #cbd5e1;border-radius:6px;margin-top:3px;" /></label>
                    <label>대출비율 LTV(%)<input id="roiLtv" type="number" step="5" value="70" style="width:100%;padding:6px;border:1px solid #cbd5e1;border-radius:6px;margin-top:3px;" /></label>
                    <label>대출금리(연 %)<input id="roiRate" type="number" step="0.1" value="4.5" style="width:100%;padding:6px;border:1px solid #cbd5e1;border-radius:6px;margin-top:3px;" /></label>
                    <label>예상 월세(원, 선택)<input id="roiRent" type="number" step="100000" value="0" style="width:100%;padding:6px;border:1px solid #cbd5e1;border-radius:6px;margin-top:3px;" /></label>
                  </div>
                  <div id="roiOutputBox" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:8px;"></div>
                </div>
              `;
              const recalcRoi = () => {
                const bid = Number(document.getElementById('roiBid')?.value || 0);
                const sell = Number(document.getElementById('roiSell')?.value || 0);
                const taxPct = Number(document.getElementById('roiTax')?.value || 0);
                const extra = Number(document.getElementById('roiCost')?.value || 0);
                const ltv = Math.max(0, Math.min(90, Number(document.getElementById('roiLtv')?.value || 0)));
                const rate = Number(document.getElementById('roiRate')?.value || 0);
                const rent = Number(document.getElementById('roiRent')?.value || 0);
                const acqTax = Math.round(bid * (taxPct / 100));
                const loan = Math.round(bid * (ltv / 100));
                const equity = Math.max(1, bid - loan + acqTax + extra);
                const totalIn = bid + acqTax + extra;
                const netProfit = sell - totalIn;
                const roiPct = ((netProfit / equity) * 100).toFixed(1);
                const monthlyInt = Math.round((loan * (rate / 100)) / 12);
                const monthlyNet = rent - monthlyInt;
                const box = document.getElementById('roiOutputBox');
                if (!box) return;
                box.innerHTML = `
                  <div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:10px;"><div style="font-size:11px;color:#64748b;">실투자금 (자기자본)</div><div style="font-size:14px;font-weight:800;">${fmtWon(equity)}</div><div style="font-size:11px;color:#64748b;">취득세 ${fmtWon(acqTax)} 포함</div></div>
                  <div style="background:${netProfit >= 0 ? '#f0fdf4' : '#fef2f2'};border:1px solid ${netProfit >= 0 ? '#86efac' : '#fca5a5'};border-radius:8px;padding:10px;"><div style="font-size:11px;color:#475569;">예상 세전 순수익 (매도)</div><div style="font-size:14px;font-weight:900;color:${netProfit >= 0 ? '#047857' : '#b91c1c'};">${fmtWon(netProfit)}</div><div style="font-size:11px;font-weight:700;">자기자본 수익률 ${roiPct}%</div></div>
                  <div style="background:#eff6ff;border:1px solid #bfdbfe;border-radius:8px;padding:10px;"><div style="font-size:11px;color:#1e40af;">월 대출이자 / 월 순현금</div><div style="font-size:14px;font-weight:800;">${fmtWon(monthlyInt)} / <span style="color:${monthlyNet >= 0 ? '#047857' : '#b91c1c'};">${fmtWon(monthlyNet)}</span></div><div style="font-size:11px;color:#475569;">대출금 ${fmtWon(loan)}</div></div>
                `;
              };
              ['roiBid','roiSell','roiTax','roiCost','roiLtv','roiRate','roiRent'].forEach((id) => {
                const inp = document.getElementById(id);
                if (inp) inp.addEventListener('input', recalcRoi);
              });
              recalcRoi();
              return;
            }

            if (docType === '예상배당표') {
              const seed = an.dividend_seed || {};
              const defBid = seed.default_bid || prop.min_price || 100000000;
              const defCost = seed.est_court_cost || 2000000;
              const claims = Array.isArray(seed.claims) && seed.claims.length
                ? seed.claims
                : [{ rank: 1, date: '-', right: '선순위 임차보증금(예시)', holder: '임차인', amount: 0, is_senior_assumed: true }];
              el.lightboxDocRawText.innerHTML = `
                <div style="background:#fff;border:1px solid #cbd5e1;border-radius:10px;padding:16px;">
                  <div style="font-weight:800;font-size:15px;color:#0f172a;margin-bottom:10px;">⚖️ 예상배당표 · 낙찰자 인수 잔액 시뮬레이터</div>
                  <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:8px;margin-bottom:12px;font-size:12px;">
                    <label>예상 낙찰가(원)<input id="divBid" type="number" step="1000000" value="${defBid}" style="width:100%;padding:6px;border:1px solid #cbd5e1;border-radius:6px;margin-top:3px;" /></label>
                    <label>집행비용(원)<input id="divCost" type="number" step="100000" value="${defCost}" style="width:100%;padding:6px;border:1px solid #cbd5e1;border-radius:6px;margin-top:3px;" /></label>
                    <label>선순위 인수보증금(원)<input id="divSenior" type="number" step="1000000" value="${claims.filter((c) => c.is_senior_assumed).reduce((a, c) => a + Number(c.amount || 0), 0)}" style="width:100%;padding:6px;border:1px solid #cbd5e1;border-radius:6px;margin-top:3px;" /></label>
                    <label>당해세·체납세금(원)<input id="divTax" type="number" step="100000" value="0" style="width:100%;padding:6px;border:1px solid #cbd5e1;border-radius:6px;margin-top:3px;" /></label>
                  </div>
                  <div id="divTableBox"></div>
                </div>
              `;
              const recalcDiv = () => {
                const bid = Number(document.getElementById('divBid')?.value || 0);
                const cost = Number(document.getElementById('divCost')?.value || 0);
                const senior = Number(document.getElementById('divSenior')?.value || 0);
                const tax = Number(document.getElementById('divTax')?.value || 0);
                let rem = Math.max(0, bid);
                const rows = [];
                const alloc = (step, name, req, canAssume) => {
                  const paid = Math.min(rem, Math.max(0, req));
                  rem -= paid;
                  const unpaid = Math.max(0, req - paid);
                  const assumed = canAssume ? unpaid : 0;
                  rows.push({ step, name, req, paid, unpaid, assumed });
                };
                alloc('1순위', '법원 경매 집행비용', cost, false);
                alloc('2순위', '당해세 · 조세채권', tax, false);
                alloc('3순위', '선순위 대항력 임차보증금', senior, true);
                const totalAssumed = rows.reduce((a, r) => a + r.assumed, 0);
                const box = document.getElementById('divTableBox');
                if (!box) return;
                box.innerHTML = `
                  <table style="width:100%;border-collapse:collapse;font-size:12px;margin-bottom:10px;">
                    <thead><tr style="background:#f1f5f9;">
                      <th style="border:1px solid #e2e8f0;padding:6px;">순위</th>
                      <th style="border:1px solid #e2e8f0;padding:6px;text-align:left;">권리 항목</th>
                      <th style="border:1px solid #e2e8f0;padding:6px;text-align:right;">청구액</th>
                      <th style="border:1px solid #e2e8f0;padding:6px;text-align:right;">예상 배당액</th>
                      <th style="border:1px solid #e2e8f0;padding:6px;text-align:right;">낙찰자 인수액</th>
                    </tr></thead>
                    <tbody>
                      ${rows.map((r) => `
                        <tr>
                          <td style="border:1px solid #e2e8f0;padding:6px;text-align:center;font-weight:700;">${r.step}</td>
                          <td style="border:1px solid #e2e8f0;padding:6px;">${escapeHtml(r.name)}</td>
                          <td style="border:1px solid #e2e8f0;padding:6px;text-align:right;">${fmtWon(r.req)}</td>
                          <td style="border:1px solid #e2e8f0;padding:6px;text-align:right;color:#047857;font-weight:700;">${fmtWon(r.paid)}</td>
                          <td style="border:1px solid #e2e8f0;padding:6px;text-align:right;color:${r.assumed > 0 ? '#b91c1c' : '#64748b'};font-weight:800;">${fmtWon(r.assumed)}</td>
                        </tr>
                      `).join('')}
                    </tbody>
                  </table>
                  <div style="padding:10px 12px;border-radius:8px;background:${totalAssumed > 0 ? '#fef2f2' : '#f0fdf4'};border:1px solid ${totalAssumed > 0 ? '#fca5a5' : '#86efac'};font-size:12.5px;">
                    <strong>최종 실질 매입가 (낙찰가 + 인수액):</strong> <strong style="font-size:14px;color:#0f172a;">${fmtWon(bid + totalAssumed)}</strong>
                    · 배당 후 잉여금(후순위·소유자 배당): <strong>${fmtWon(rem)}</strong>
                  </div>
                `;
              };
              ['divBid','divCost','divSenior','divTax'].forEach((id) => {
                const inp = document.getElementById(id);
                if (inp) inp.addEventListener('input', recalcDiv);
              });
              recalcDiv();
            }
          })
          .catch(() => {
            if (state.lightbox.open && state.lightbox.propId === targetPid && state.lightbox.docType === docType) {
              el.lightboxDocRawText.textContent = '분석 데이터를 불러오는 중 오류가 발생했습니다.';
            }
          });
        return;
      }

      // Raw extracted text preview disabled per user preference (show clean PDF viewer or empty upload box)
      // For 건축물대장: hide only the inner dropzone (keep parent lightboxDocEmpty visible so lightboxDocRawWrap renders!)
    if (docType === '건축물대장' && prop && prop.id) {
      if (el.lightboxDocDropzone) el.lightboxDocDropzone.classList.add('hidden');
      el.lightboxDocRawTitle.textContent = '🏢 국토부 공식 건축물대장 표제부 (실시간 무료 조회)';
      el.lightboxDocRawText.innerHTML = '<div style="padding:14px;color:#475569;">국토교통부 건축물대장정보 API에서 표제부를 불러오는 중...</div>';
      el.lightboxDocRawWrap.classList.remove('hidden');
      const targetPropId = prop.id;
      apiFetch(`/api/properties/${targetPropId}/building-ledger`)
        .then((res) => {
          if (!state.lightbox.open || state.lightbox.propId !== targetPropId || state.lightbox.docType !== '건축물대장') return;
          if (!res || !res.ok) {
            el.lightboxDocRawText.textContent = (res && res.reason) || '건축물대장 정보를 불러오지 못했습니다.';
            return;
          }
          const recap = res.recap || null;
          const blds = Array.isArray(res.buildings) ? res.buildings : [];
          const flrs = Array.isArray(res.floors) ? res.floors : [];
          if (!blds.length && !recap) {
            el.lightboxDocRawText.textContent = res.message || '해당 필지에 등재된 건축물대장이 없습니다 (토지·나대지).';
            return;
          }
          const recapHtml = recap ? `
            <div style="background:#f0f9ff;border:1.5px solid #7dd3fc;border-radius:10px;padding:12px 14px;margin-bottom:12px;">
              <div style="font-weight:800;font-size:13.5px;color:#0369a1;margin-bottom:8px;">📋 총괄표제부 (전체 필지 합계 · ${recap.main_bld_cnt || blds.length}개 동)</div>
              <table style="width:100%;border-collapse:collapse;font-size:12.5px;background:#fff;">
                <tr>
                  <th style="width:18%;background:#f8fafc;border:1px solid #cbd5e1;padding:6px 8px;text-align:left;">대지면적</th>
                  <td style="width:32%;border:1px solid #cbd5e1;padding:6px 8px;"><strong>${Number(recap.plat_area_m2 || 0).toLocaleString()}㎡</strong></td>
                  <th style="width:18%;background:#f8fafc;border:1px solid #cbd5e1;padding:6px 8px;text-align:left;">연면적 / 건축면적</th>
                  <td style="width:32%;border:1px solid #cbd5e1;padding:6px 8px;"><strong>${Number(recap.tot_area_m2 || 0).toLocaleString()}㎡</strong> / ${Number(recap.arch_area_m2 || 0).toLocaleString()}㎡</td>
                </tr>
                <tr>
                  <th style="background:#f8fafc;border:1px solid #cbd5e1;padding:6px 8px;text-align:left;">건폐율 / 용적률</th>
                  <td style="border:1px solid #cbd5e1;padding:6px 8px;">${recap.bc_rat || 0}% / ${recap.vl_rat || 0}%</td>
                  <th style="background:#f8fafc;border:1px solid #cbd5e1;padding:6px 8px;text-align:left;">총 주차 / 승인일</th>
                  <td style="border:1px solid #cbd5e1;padding:6px 8px;">${recap.tot_pkng_cnt || 0}대 · ${escapeHtml(recap.use_apr_day || '-')}</td>
                </tr>
              </table>
            </div>
          ` : '';
          const cardsHtml = blds.map((b, i) => `
            <div style="background:#fff;border:1px solid #cbd5e1;border-radius:10px;padding:14px 16px;margin-bottom:12px;">
              <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;border-bottom:1.5px solid #1e3a8a;padding-bottom:6px;gap:8px;flex-wrap:wrap;">
                <strong style="font-size:14px;color:#0f172a;">[${i + 1}] ${escapeHtml(b.bld_name || '주건축물')} <span style="font-size:11.5px;color:#64748b;font-weight:600;">(${escapeHtml(b.regstr_type || '표제부')})</span></strong>
                <span style="font-size:11.5px;font-weight:700;padding:2px 8px;border-radius:999px;background:#eff6ff;color:#1d4ed8;">${escapeHtml(b.main_purpose || '-')}</span>
              </div>
              <table style="width:100%;border-collapse:collapse;font-size:12.5px;">
                <tr>
                  <th style="width:18%;background:#f8fafc;border:1px solid #e2e8f0;padding:6px 8px;text-align:left;">주용도</th>
                  <td style="width:32%;border:1px solid #e2e8f0;padding:6px 8px;">${escapeHtml(b.main_purpose || '-')}</td>
                  <th style="width:18%;background:#f8fafc;border:1px solid #e2e8f0;padding:6px 8px;text-align:left;">구조 / 지붕</th>
                  <td style="width:32%;border:1px solid #e2e8f0;padding:6px 8px;">${escapeHtml(b.structure || '-')} / ${escapeHtml(b.roof || '-')}</td>
                </tr>
                <tr>
                  <th style="background:#f8fafc;border:1px solid #e2e8f0;padding:6px 8px;text-align:left;">층수 / 승강기</th>
                  <td style="border:1px solid #e2e8f0;padding:6px 8px;">${escapeHtml(b.floors || '-')} · 승강기 ${Number(b.elevators || 0)}대</td>
                  <th style="background:#f8fafc;border:1px solid #e2e8f0;padding:6px 8px;text-align:left;">주차대수</th>
                  <td style="border:1px solid #e2e8f0;padding:6px 8px;">${escapeHtml(b.parking || '-')}</td>
                </tr>
                <tr>
                  <th style="background:#f8fafc;border:1px solid #e2e8f0;padding:6px 8px;text-align:left;">대지 / 연면적</th>
                  <td style="border:1px solid #e2e8f0;padding:6px 8px;">${Number(b.plat_area_m2 || 0).toLocaleString()}㎡ / <strong>${Number(b.tot_area_m2 || 0).toLocaleString()}㎡</strong></td>
                  <th style="background:#f8fafc;border:1px solid #e2e8f0;padding:6px 8px;text-align:left;">건폐율 / 용적률</th>
                  <td style="border:1px solid #e2e8f0;padding:6px 8px;">${b.bc_rat || 0}% / ${b.vl_rat || 0}%</td>
                </tr>
                <tr>
                  <th style="background:#f8fafc;border:1px solid #e2e8f0;padding:6px 8px;text-align:left;">허가일 / 착공일</th>
                  <td style="border:1px solid #e2e8f0;padding:6px 8px;">${escapeHtml(b.pms_day || '-')} / ${escapeHtml(b.stcns_day || '-')}</td>
                  <th style="background:#f8fafc;border:1px solid #e2e8f0;padding:6px 8px;text-align:left;">사용승인일</th>
                  <td style="border:1px solid #e2e8f0;padding:6px 8px;"><strong>${escapeHtml(b.use_apr_day || '-')}</strong></td>
                </tr>
              </table>
            </div>
          `).join('');
          const floorsHtml = flrs.length ? `
            <div style="background:#fff;border:1px solid #cbd5e1;border-radius:10px;padding:12px 14px;">
              <div style="font-weight:800;font-size:13px;color:#0f172a;margin-bottom:8px;">📑 층별 현황 (${flrs.length}건)</div>
              <table style="width:100%;border-collapse:collapse;font-size:12px;">
                <thead>
                  <tr style="background:#f1f5f9;">
                    <th style="border:1px solid #e2e8f0;padding:5px 7px;text-align:left;">동</th>
                    <th style="border:1px solid #e2e8f0;padding:5px 7px;text-align:left;">층</th>
                    <th style="border:1px solid #e2e8f0;padding:5px 7px;text-align:left;">구조</th>
                    <th style="border:1px solid #e2e8f0;padding:5px 7px;text-align:left;">세부 용도</th>
                    <th style="border:1px solid #e2e8f0;padding:5px 7px;text-align:right;">면적(㎡)</th>
                  </tr>
                </thead>
                <tbody>
                  ${flrs.map((f) => `
                    <tr>
                      <td style="border:1px solid #e2e8f0;padding:5px 7px;">${escapeHtml(f.dong || '-')}</td>
                      <td style="border:1px solid #e2e8f0;padding:5px 7px;font-weight:700;">${escapeHtml(f.floor || '-')}</td>
                      <td style="border:1px solid #e2e8f0;padding:5px 7px;">${escapeHtml(f.structure || '-')}</td>
                      <td style="border:1px solid #e2e8f0;padding:5px 7px;">${escapeHtml(f.purpose || '-')}</td>
                      <td style="border:1px solid #e2e8f0;padding:5px 7px;text-align:right;font-variant-numeric:tabular-nums;">${Number(f.area_m2 || 0).toLocaleString()}</td>
                    </tr>
                  `).join('')}
                </tbody>
              </table>
            </div>
          ` : '';
          el.lightboxDocRawText.innerHTML = recapHtml + cardsHtml + floorsHtml;
        })
        .catch(() => {
          if (state.lightbox.open && state.lightbox.propId === targetPropId && state.lightbox.docType === '건축물대장') {
            el.lightboxDocRawText.textContent = '건축물대장 실시간 조회에 실패했습니다. PDF를 직접 올리실 수 있습니다.';
          }
        });
    } else {
      if (el.lightboxDocDropzone) el.lightboxDocDropzone.classList.remove('hidden');
      el.lightboxDocRawWrap.classList.add('hidden');
    }
  }

  async function maybeAutoSyncCourtDocs(prop, opts = {}) {
    if (!prop || !prop.id) return;
    const isCourt = String(prop.source || '').includes('대법원') || String(prop.case_number || '').includes('타경');
    if (!isCourt) return;
    const docsArr = Array.isArray(prop.documents) ? prop.documents : [];
    const photosArr = Array.isArray(prop.photos) ? prop.photos : [];
    if (docsArr.length > 0 || photosArr.length > 0) return;
    if (prop.court_docs_synced_at) return;
    if (state._autoCourtDocTried.has(prop.id) || state._autoCourtDocInFlight.has(prop.id)) return;

    state._autoCourtDocTried.add(prop.id);
    state._autoCourtDocInFlight.add(prop.id);
    showToast('대법원 서류·사진을 자동으로 불러오는 중입니다...', 'info');

    const syncBtn = document.getElementById('btnSyncCourtDocsDetail');
    const origBtnText = syncBtn ? syncBtn.textContent : '';
    if (syncBtn) {
      syncBtn.disabled = true;
      syncBtn.textContent = '대법원 서류·사진 자동 불러오는 중...';
    }
    if (opts.fromModal && state.lightbox.open && state.lightbox.propId === prop.id) {
      renderLightbox();
    }

    try {
      const res = await apiFetch(`/api/properties/${prop.id}/sync-court-docs`, { method: 'POST' });
      state._autoCourtDocInFlight.delete(prop.id);
      if (res && res.ok && res.property) {
        const updated = res.property;
        if (state.selectedId === prop.id && state.detailOpen) {
          state.selectedDetail = updated;
          state.currentDetail = updated;
          await selectProperty(prop.id);
        }
        if (state.lightbox.open && state.lightbox.propId === prop.id) {
          state.lightbox.prop = updated;
          const newPhotos = Array.isArray(updated.photos) ? updated.photos : [];
          if (newPhotos.length > 0) {
            state.lightbox.photos = newPhotos;
          }
          renderLightbox();
        }
        showToast(res.message || '대법원 서류·사진 자동 수집 완료!', 'success');
      }
    } catch {
      state._autoCourtDocInFlight.delete(prop.id);
      if (state.lightbox.open && state.lightbox.propId === prop.id) {
        renderLightbox();
      }
    } finally {
      if (syncBtn) {
        syncBtn.disabled = false;
        syncBtn.textContent = origBtnText || '📄 대법원 서류·사진 자동 가져오기';
      }
    }
  }

  function renderLightboxSidebar(prop) {
    if (!prop) {
      el.lightboxSidebar.innerHTML = '';
      return;
    }
    const links = getExternalPortalLinks(prop);
    const mode = state.lightbox.mode || 'photo';
    const activeDocType = state.lightbox.docType || '';
    const photoCount = getPropertyPhotos(prop).length;

    const isOnbidModal = (prop.source || '').includes('온비드') || String(prop.case_number || '').startsWith('온비드-');
    const modalDocTypes = isOnbidModal
      ? ['재산명세서', '감정평가서', '공매공고문', '등기부등본', '건축물대장']
      : REPORT_DOC_TYPES;

    const docButtonsHtml = modalDocTypes.map((dt) => {
      const count = getDocsByType(prop, dt).length;
      const isActive = mode === 'doc' && (activeDocType === dt || (dt === '공매공고문' && activeDocType === '공고문&첨부파일'));
      const label = dt === '재산명세서' ? '재산명세서(공매)' : dt;
      return `
        <button type="button" class="lb-side-item ${isActive ? 'active' : ''}" data-lb-action="mode-doc" data-lb-doctype="${escapeHtml(dt)}" ${isActive ? 'aria-current="true"' : ''}>
          <span class="lb-side-label-wrap">
            ${count > 0 ? '<span class="lb-side-dot" aria-hidden="true"></span>' : ''}
            <span>${escapeHtml(label)}</span>
          </span>
          ${count > 0
            ? `<span class="lb-side-badge has-docs">${count}</span>`
            : '<span class="lb-side-arrow">›</span>'}
        </button>
      `;
    }).join('');

    el.lightboxSidebar.innerHTML = `
      <div class="lb-side-group">
        <div class="lb-side-title">기본정보</div>
        <button type="button" class="lb-side-item ${mode === 'map' ? 'active' : ''}" data-lb-action="mode-map" ${mode === 'map' ? 'aria-current="true"' : ''}>
          <span>🗺 지도 (본건·인근물건)</span>
          <span class="lb-side-arrow">${mode === 'map' ? '●' : '›'}</span>
        </button>
        <button type="button" class="lb-side-item ${mode === 'photo' ? 'active' : ''}" data-lb-action="mode-photo" ${mode === 'photo' ? 'aria-current="true"' : ''}>
          <span>📷 사진보기</span>
          <span class="lb-side-badge">${photoCount}</span>
        </button>
        <a class="lb-side-item" ${buildSmartLinkAttrs(links.kakaoRoadview)}>
          <span>📍 카카오 로드뷰</span>
          <span class="lb-side-arrow">↗</span>
        </a>
        <a class="lb-side-item" ${buildSmartLinkAttrs(links.kakaoMap)}>
          <span>🗺 카카오지도</span>
          <span class="lb-side-arrow">↗</span>
        </a>
        <a class="lb-side-item" ${buildSmartLinkAttrs(links.naverMap)}>
          <span>🧭 네이버지도</span>
          <span class="lb-side-arrow">↗</span>
        </a>
      </div>

      <div class="lb-side-group">
        <div class="lb-side-title">문서</div>
        ${docButtonsHtml}
      </div>

      <div class="lb-side-group">
        <div class="lb-side-title">기능</div>
        ${REPORT_TOOL_TYPES.map((t) => {
          const isAct = mode === 'doc' && activeDocType === t.key;
          return `
            <button type="button" class="lb-side-item ${isAct ? 'active' : ''}" data-lb-action="mode-doc" data-lb-doctype="${escapeHtml(t.key)}" ${isAct ? 'aria-current="true"' : ''}>
              <span class="lb-side-label-wrap">
                <span class="lb-side-dot" aria-hidden="true"></span>
                <span>${escapeHtml(t.label)}</span>
              </span>
              <span class="lb-side-arrow">›</span>
            </button>
          `;
        }).join('')}
      </div>

      <div class="lb-side-group">
        <div class="lb-side-title">외부 바로가기</div>
        <a class="lb-side-item" ${buildSmartLinkAttrs(links.disco)}>
          <span>디스코(DISCO)${links.disco.isDirect ? '<span class="direct-link-tag">직결</span>' : ''}</span>
          <span class="lb-side-arrow">↗</span>
        </a>
        <a class="lb-side-item" ${buildSmartLinkAttrs(links.eum)}>
          <span>토지이음${links.eum.isDirect ? '<span class="direct-link-tag">직결</span>' : ''}</span>
          <span class="lb-side-arrow">↗</span>
        </a>
        <a class="lb-side-item" ${buildSmartLinkAttrs(links.molit)}>
          <span>국토부 실거래가</span>
          <span class="lb-side-arrow">↗</span>
        </a>
        <a class="lb-side-item" ${buildSmartLinkAttrs(links.onbid)}>
          <span>온비드</span>
          <span class="lb-side-arrow">↗</span>
        </a>
        <a class="lb-side-item" ${buildSmartLinkAttrs(links.naverLand)}>
          <span>네이버 부동산</span>
          <span class="lb-side-arrow">↗</span>
        </a>
        <a class="lb-side-item" ${buildSmartLinkAttrs(links.asil)}>
          <span>아실</span>
          <span class="lb-side-arrow">↗</span>
        </a>
        <a class="lb-side-item" ${buildSmartLinkAttrs(links.hogangnono)}>
          <span>호갱노노</span>
          <span class="lb-side-arrow">↗</span>
        </a>
        <a class="lb-side-item" ${buildSmartLinkAttrs(links.bdsplanet)}>
          <span>부동산플래닛${links.bdsplanet.isDirect ? '<span class="direct-link-tag">직결</span>' : ''}</span>
          <span class="lb-side-arrow">↗</span>
        </a>
      </div>
    `;
  }

  function renderLightbox() {
    const { prop, photos, index, mode, docType } = state.lightbox;
    if (!prop) return;

    el.lightboxCaseBadge.textContent = prop.case_number || prop.property_type || '물건';
    el.lightboxTitle.textContent = prop.address || prop.title || '물건 리포트';

    el.lightboxPhotoPanel.classList.toggle('hidden', mode !== 'photo');
    el.lightboxMapPanel.classList.toggle('hidden', mode !== 'map');
    el.lightboxDocPanel.classList.toggle('hidden', mode !== 'doc');

    if (mode === 'photo') {
      const sceneList = Array.isArray(state.lightbox.scenePhotos) ? state.lightbox.scenePhotos : [];
      const mapList = Array.isArray(state.lightbox.mapPhotos) ? state.lightbox.mapPhotos : [];
      const otherList = Array.isArray(state.lightbox.otherPhotos) ? state.lightbox.otherPhotos : [];

      if (el.lightboxPhotoPanel) {
        let catSlot = document.getElementById('lightboxCategoryTabsSlot');
        if (!catSlot) {
          catSlot = document.createElement('div');
          catSlot.id = 'lightboxCategoryTabsSlot';
          catSlot.style.cssText = 'display:flex;align-items:center;justify-content:flex-start;gap:8px;padding:8px 14px 4px;flex-shrink:0;';
          el.lightboxPhotoPanel.insertBefore(catSlot, el.lightboxPhotoPanel.firstChild);
        }
        catSlot.innerHTML = '';
        if (
          globalThis.PhotoViewerEnhancer
          && typeof globalThis.PhotoViewerEnhancer.renderCategoryTabs === 'function'
          && (sceneList.length > 0 || mapList.length > 0)
        ) {
          const tabsEl = globalThis.PhotoViewerEnhancer.renderCategoryTabs(
            sceneList.length,
            mapList.length,
            state.lightbox.activeCategoryTab || 'scene',
            (nextTab) => {
              state.lightbox.activeCategoryTab = nextTab;
              state.lightbox.showOtherPhotos = false;
              const baseList = nextTab === 'map' ? state.lightbox.mapPhotos : state.lightbox.scenePhotos;
              state.lightbox.photoMeta = baseList;
              state.lightbox.photos = baseList.map((p) => p.url);
              state.lightbox.index = 0;
              state.lightbox.zoom = 1.0;
              renderLightbox();
            },
          );
          if (tabsEl) {
            catSlot.classList.remove('hidden');
            catSlot.appendChild(tabsEl);
          } else {
            catSlot.classList.add('hidden');
          }
        } else {
          catSlot.classList.add('hidden');
        }
      }

      const metaList = Array.isArray(state.lightbox.photoMeta) ? state.lightbox.photoMeta : [];
      el.lightboxThumbStrip.innerHTML = `
        ${photos.map((url, idx) => {
          const meta = metaList[idx];
          const thumbSrc = (meta && meta.thumb_url) ? meta.thumb_url : url;
          return `
            <button type="button" class="lightbox-thumb-item ${idx === index ? 'active' : ''}" data-lb-idx="${idx}" role="option" aria-selected="${idx === index}" title="${idx + 1}번 사진">
              <img src="${escapeHtml(thumbSrc)}" alt="썸네일 ${idx + 1}" loading="lazy" />
              <span class="lightbox-thumb-num">${idx + 1}</span>
            </button>
          `;
        }).join('')}
        <button type="button" class="lightbox-thumb-add" data-lb-upload="true" title="현장 사진 또는 감정평가서 PDF에서 사진 자동 추출">
          <span>＋</span>
          <span>사진·PDF</span>
        </button>
      `;

      if (
        otherList.length > 0
        && el.lightboxThumbStrip
        && globalThis.PhotoViewerEnhancer
        && typeof globalThis.PhotoViewerEnhancer.renderOtherSymbolToggle === 'function'
      ) {
        const toggleBtn = globalThis.PhotoViewerEnhancer.renderOtherSymbolToggle(otherList, (expanded) => {
          state.lightbox.showOtherPhotos = expanded;
          const baseList = state.lightbox.activeCategoryTab === 'map'
            ? state.lightbox.mapPhotos
            : state.lightbox.scenePhotos;
          const combined = expanded ? [...baseList, ...otherList] : baseList;
          state.lightbox.photoMeta = combined;
          state.lightbox.photos = combined.map((p) => p.url);
          state.lightbox.index = Math.min(state.lightbox.index, Math.max(0, combined.length - 1));
          renderLightbox();
        });
        if (toggleBtn) {
          toggleBtn.dataset.expanded = state.lightbox.showOtherPhotos ? 'true' : 'false';
          toggleBtn.setAttribute('aria-pressed', state.lightbox.showOtherPhotos ? 'true' : 'false');
          toggleBtn.classList.toggle('is-expanded', Boolean(state.lightbox.showOtherPhotos));
          toggleBtn.textContent = state.lightbox.showOtherPhotos
            ? `타 기호 사진 ${otherList.length}장 접기`
            : `평가서 내 타 기호 사진 ${otherList.length}장 더보기`;
          el.lightboxThumbStrip.appendChild(toggleBtn);
        }
      }

      renderLightboxStageOnly();
      if (
        photos.length > 1
        && globalThis.PhotoViewerEnhancer
        && typeof globalThis.PhotoViewerEnhancer.preloadNeighbors === 'function'
      ) {
        globalThis.PhotoViewerEnhancer.preloadNeighbors(photos, index);
      }
    } else if (mode === 'map') {
      renderLightboxInlineMap(prop);
    } else if (mode === 'doc') {
      renderLightboxDocViewer(prop, docType || '매각물건명세서');
    }

    renderLightboxSidebar(prop);
  }

  async function handleUploadPropertyDocument(propId, docType, file) {
    if (!propId || !file) return;
    const lower = String(file.name || '').toLowerCase();
    if (!lower.endsWith('.pdf') && !lower.endsWith('.txt')) {
      showToast('PDF 또는 TXT 문서 파일만 업로드할 수 있습니다.', 'warning');
      return;
    }

    const formData = new FormData();
    formData.append('file', file);

    el.btnLightboxDocUpload.disabled = true;
    const origBtnText = el.btnLightboxDocUpload.textContent;
    el.btnLightboxDocUpload.textContent = '업로드·분석 중...';

    try {
      const url = `/api/properties/${propId}/documents?doc_type=${encodeURIComponent(docType || '')}`;
      const res = await apiFetch(url, {
        method: 'POST',
        body: formData,
      });

      const updatedProp = (res && res.property && res.property.id)
        ? res.property
        : await apiFetch(`/api/properties/${propId}`);

      const updatedDocs = getPropertyDocuments(updatedProp);
      const updatedPhotos = getPropertyPhotos(updatedProp);
      const extractedPhotos = Number((res && res.extracted_photos) || 0);

      // Sync state everywhere
      state.properties = (state.properties || []).map((p) => (
        p.id === propId ? { ...p, ...updatedProp, documents: updatedDocs, photos: updatedPhotos } : p
      ));
      state.redev.items = (state.redev.items || []).map((p) => (
        p.id === propId ? { ...p, ...updatedProp, documents: updatedDocs, photos: updatedPhotos } : p
      ));
      if (state.selectedDetail && state.selectedDetail.id === propId) {
        state.selectedDetail = { ...state.selectedDetail, ...updatedProp, documents: updatedDocs, photos: updatedPhotos };
      }

      renderPropertyTable();
      if (state.activeTab === 'redev') {
        renderRedevPropertyTable();
      }
      if (state.detailOpen && state.selectedDetail && state.selectedDetail.id === propId) {
        renderPropertyDetail(state.selectedDetail);
      }

      if (state.lightbox.open && state.lightbox.propId === propId) {
        const nextProp = findPropertyById(propId) || updatedProp;
        const targetType = (res && res.document && res.document.doc_type) || docType || state.lightbox.docType;
        const matchingDocs = getDocsByType(nextProp, targetType);
        state.lightbox.prop = nextProp;
        state.lightbox.photos = updatedPhotos;
        state.lightbox.mode = 'doc';
        state.lightbox.docType = targetType;
        state.lightbox.docIndex = Math.max(0, matchingDocs.length - 1);
        renderLightbox();
      }

      const meta = (res && res.meta) || {};
      const ocrTag = meta.used_ocr ? ' · 스캔본 OCR 인식' : '';
      const charTag = meta.char_count ? ` · ${Number(meta.char_count).toLocaleString()}자` : '';
      const photoTag = extractedPhotos > 0 ? ` · 사진 ${extractedPhotos}장` : '';
      if (meta.is_scanned && !meta.used_ocr && Number(meta.char_count || 0) < 20) {
        showToast(`${docType} 등록 완료 (스캔본 텍스트 미추출: ${meta.ocr_error || '이미지 문서'})`, 'warning');
      } else {
        showToast(`${docType} 등록·분석 완료!${charTag}${ocrTag}${photoTag}`, 'success');
      }
    } catch (err) {
      showToast(`문서 업로드 실패: ${err.message}`, 'error');
    } finally {
      el.btnLightboxDocUpload.disabled = false;
      el.btnLightboxDocUpload.textContent = origBtnText;
    }
  }

  async function handleUploadPropertyPhoto(propId, file) {
    if (!propId || !file) return;
    const lower = String(file.name || '').toLowerCase();
    const isPdf = lower.endsWith('.pdf');
    const isImg = lower.endsWith('.jpg') || lower.endsWith('.jpeg') || lower.endsWith('.png') || lower.endsWith('.webp');
    if (!isPdf && !isImg) {
      showToast('JPG, PNG, WEBP 이미지 또는 감정평가서 PDF 파일만 업로드할 수 있습니다.', 'warning');
      return;
    }

    const prevProp = findPropertyById(propId);
    const prevCount = prevProp ? getPropertyPhotos(prevProp).length : 0;

    const formData = new FormData();
    formData.append('file', file);

    try {
      const res = await apiFetch(`/api/properties/${propId}/photos`, {
        method: 'POST',
        body: formData,
      });

      let updatedPhotos = null;
      if (res && Array.isArray(res.photos)) {
        updatedPhotos = res.photos;
      } else if (res && res.property && Array.isArray(res.property.photos)) {
        updatedPhotos = res.property.photos;
      } else if (res && res.item && Array.isArray(res.item.photos)) {
        updatedPhotos = res.item.photos;
      }

      if (!updatedPhotos) {
        const refreshed = await apiFetch(`/api/properties/${propId}`);
        updatedPhotos = getPropertyPhotos(refreshed);
      }

      const addedCount = Number(
        res && (res.added_count ?? res.added ?? res.extracted_count ?? res.count)
          ? (res.added_count ?? res.added ?? res.extracted_count ?? res.count)
          : Math.max(0, updatedPhotos.length - prevCount)
      );

      // Update local state everywhere
      state.properties = (state.properties || []).map((p) => (
        p.id === propId ? { ...p, photos: updatedPhotos } : p
      ));
      state.redev.items = (state.redev.items || []).map((p) => (
        p.id === propId ? { ...p, photos: updatedPhotos } : p
      ));
      if (state.selectedDetail && state.selectedDetail.id === propId) {
        state.selectedDetail = { ...state.selectedDetail, photos: updatedPhotos };
      }

      // Refresh table thumbnail & detail view
      renderPropertyTable();
      if (state.activeTab === 'redev') {
        renderRedevPropertyTable();
      }
      if (state.detailOpen && state.selectedDetail && state.selectedDetail.id === propId) {
        renderPropertyDetail(state.selectedDetail);
      }
      if (state.lightbox.open && state.lightbox.propId === propId) {
        const nextProp = findPropertyById(propId) || { ...state.lightbox.prop, photos: updatedPhotos };
        state.lightbox.prop = nextProp;
        state.lightbox.photos = updatedPhotos;
        if (updatedPhotos.length > 0 && prevCount === 0) {
          state.lightbox.index = 0;
        } else if (updatedPhotos.length > prevCount) {
          state.lightbox.index = prevCount;
        }
        state.lightbox.zoom = 1.0;
        renderLightbox();
      }

      if (isPdf) {
        if (addedCount > 0) {
          showToast(`감정평가서 PDF에서 사진 ${addedCount}장을 자동 추출했습니다!`, 'success');
        } else {
          showToast('PDF를 분석했으나 추출 가능한 현장 사진을 찾지 못했습니다.', 'warning');
        }
      } else {
        showToast(`사진 ${Math.max(1, addedCount)}장이 추가되었습니다!`, 'success');
      }
    } catch (err) {
      showToast(`사진 업로드/추출 실패: ${err.message}`, 'error');
    }
  }

  /* ------------------------------------------------------------------------
     Feature B: Madang-Style Interactive Map Tab (Leaflet OSM + Offline SVG)
     ------------------------------------------------------------------------ */

  function syncMapQuickFilterPills() {
    if (!el.mapQuickFilters) return;
    const activeMap = {
      active: state.mapStatusFilter === '진행중',
      new: state.mapStatusFilter === '신건',
      onbid: state.source === '온비드공매',
      exclude_share: state.shareFilter === 'exclude_share',
      no_farmland_cert: state.farmlandCert === 'false',
      grade_ab: state.grades === 'A,B',
    };
    el.mapQuickFilters.querySelectorAll('button[data-map-filter]').forEach((btn) => {
      const isAct = Boolean(activeMap[btn.dataset.mapFilter]);
      btn.classList.toggle('active', isAct);
      btn.setAttribute('aria-pressed', String(isAct));
    });
  }

  function buildMadangPinHtml(item, isSelected, overlapCount = 1) {
    const colorCls = getPinColorClass(item.property_type);
    const grade = item.signal_grade || 'B';
    const rate = calcMinRate(item.min_price, item.appraisal_price);
    const baseM2 = Number(item.building_area_m2 || 0) > 0 ? item.building_area_m2 : item.land_area_m2;
    const pyStr = formatPyeongOnly(baseM2);
    const shortType = String(item.property_type || '물건').split('/')[0].slice(0, 6);

    return `
      <div class="madang-v2-pin ${isSelected ? 'selected' : ''}" data-pin-id="${item.id}">
        ${overlapCount > 1 ? `<span class="mv2-overlap-badge">${overlapCount}</span>` : ''}
        <div class="mv2-card">
          <div class="mv2-head ${colorCls}">
            <span>${escapeHtml(shortType)}</span>
            <span class="mv2-mini-grade">${escapeHtml(grade)}</span>
          </div>
          <div class="mv2-body">
            ${pyStr ? `<div class="mv2-area">${escapeHtml(pyStr)}</div>` : ''}
            <div class="mv2-price">${escapeHtml(formatKRWShort(item.min_price))}</div>
          </div>
        </div>
        ${rate ? `<span class="mv2-rate-pill">${Math.round(Number(rate))}%</span>` : ''}
        <span class="mv2-dot"></span>
      </div>
    `;
  }

  function initMapEngine() {
    if (window.L) {
      el.mapEngineBadge.textContent = 'OSM 지도 (0원)';
      if (!state.leafletMap) {
        el.mapCanvas.innerHTML = '';
        const map = window.L.map(el.mapCanvas, {
          center: [36.8, 127.5],
          zoom: 7,
          zoomControl: false,
        });
        window.L.control.zoom({ position: 'bottomright' }).addTo(map);
        const layers = addKoreanBaseTileLayer(map, { showRedevWms: false, withLayerControl: false });
        if (window.MissgoMapExt && typeof window.MissgoMapExt.attachToMap === 'function') {
          state.missgoFullMap = window.MissgoMapExt.attachToMap(map, {
            mode: 'full',
            container: el.mapCanvas,
            vworldKey: state.vworldKey || '',
            baseLayer: layers.baseLayer,
            satLayer: layers.satLayer,
            toast: showToast,
          });
        }
        state.leafletMarkersLayer = window.L.layerGroup().addTo(map);
        map.on('zoomend', () => {
          updateClusterToggleUI();
          renderMapPins();
        });
        state.leafletMap = map;
      }
      return;
    }

    // Offline interactive Korea Geo-Grid SVG fallback
    el.mapEngineBadge.textContent = '오프라인 지리 격자';
    if (!document.getElementById('offlineMapWrap')) {
      el.mapCanvas.innerHTML = `
        <div id="offlineMapWrap" class="offline-map-wrap">
          <div id="offlineMapViewport" class="offline-map-viewport">
            <svg class="offline-map-svg" viewBox="0 0 1000 1000" preserveAspectRatio="none" xmlns="http://www.w3.org/2000/svg">
              <defs>
                <pattern id="geoGrid" width="80" height="80" patternUnits="userSpaceOnUse">
                  <path d="M 80 0 L 0 0 0 80" fill="none" stroke="#cbd5e1" stroke-width="0.8" opacity="0.7"/>
                </pattern>
              </defs>
              <rect width="1000" height="1000" fill="url(#geoGrid)"/>
              <!-- Stylized South Korea Silhouette -->
              <path d="M330 140 L510 110 L650 185 L740 360 L795 570 L765 715 L635 785 L435 835 L295 795 L265 620 L295 450 L245 310 Z"
                fill="#ffffff" stroke="#93c5fd" stroke-width="3" opacity="0.92"/>
              <!-- Jeju Island -->
              <ellipse cx="290" cy="925" rx="70" ry="26" fill="#ffffff" stroke="#93c5fd" stroke-width="3" opacity="0.92"/>
              <!-- Province Labels -->
              <g font-size="22" font-weight="700" fill="#94a3b8" text-anchor="middle">
                <text x="360" y="240">서울·수도권</text>
                <text x="580" y="230">강원</text>
                <text x="410" y="420">충청</text>
                <text x="640" y="510">경북</text>
                <text x="410" y="650">전라</text>
                <text x="680" y="690">부산·경남</text>
                <text x="290" y="932">제주</text>
              </g>
            </svg>
            <div id="offlinePinsLayer" class="offline-pins-layer"></div>
          </div>
          <div class="offline-zoom-controls">
            <button type="button" id="btnOfflineZoomIn" class="offline-zoom-btn" aria-label="확대">+</button>
            <button type="button" id="btnOfflineZoomOut" class="offline-zoom-btn" aria-label="축소">−</button>
          </div>
        </div>
      `;
      bindOfflineMapPanZoom();
    }
  }

  function applyOfflineTransform() {
    const vp = document.getElementById('offlineMapViewport');
    if (!vp) return;
    const s = state.offlineMapState;
    vp.style.transform = `translate(${s.tx}px, ${s.ty}px) scale(${s.scale})`;
  }

  function bindOfflineMapPanZoom() {
    const wrap = document.getElementById('offlineMapWrap');
    if (!wrap) return;
    const s = state.offlineMapState;

    wrap.addEventListener('mousedown', (e) => {
      if (e.target.closest('.madang-pin') || e.target.closest('button')) return;
      s.dragging = true;
      s.startX = e.clientX - s.tx;
      s.startY = e.clientY - s.ty;
      wrap.classList.add('dragging');
    });
    window.addEventListener('mousemove', (e) => {
      if (!s.dragging) return;
      s.tx = e.clientX - s.startX;
      s.ty = e.clientY - s.startY;
      applyOfflineTransform();
    });
    window.addEventListener('mouseup', () => {
      if (!s.dragging) return;
      s.dragging = false;
      wrap.classList.remove('dragging');
    });
    wrap.addEventListener('wheel', (e) => {
      e.preventDefault();
      const delta = e.deltaY < 0 ? 1.15 : 0.87;
      s.scale = Math.max(0.7, Math.min(3.5, s.scale * delta));
      applyOfflineTransform();
      updateClusterToggleUI();
      renderMapPins();
    }, { passive: false });

    const btnIn = document.getElementById('btnOfflineZoomIn');
    const btnOut = document.getElementById('btnOfflineZoomOut');
    if (btnIn) {
      btnIn.addEventListener('click', () => {
        s.scale = Math.min(3.5, s.scale * 1.25);
        applyOfflineTransform();
        updateClusterToggleUI();
        renderMapPins();
      });
    }
    if (btnOut) {
      btnOut.addEventListener('click', () => {
        s.scale = Math.max(0.7, s.scale * 0.8);
        applyOfflineTransform();
        updateClusterToggleUI();
        renderMapPins();
      });
    }
  }

  function shouldShowClusters() {
    if (state.forceClusterMode === true) return true;
    if (state.forceClusterMode === false) return false;
    if (state.leafletMap) {
      return state.leafletMap.getZoom() <= 9;
    }
    return state.offlineMapState.scale < 1.35;
  }

  function updateClusterToggleUI() {
    if (!el.btnToggleCluster) return;
    const isCluster = shouldShowClusters();
    el.btnToggleCluster.classList.toggle('active', isCluster);
    el.btnToggleCluster.setAttribute('aria-pressed', String(isCluster));
    el.btnToggleCluster.querySelector('span').textContent = isCluster ? '클러스터 ON' : '개별핀 모드';
  }

  function buildRegionClusters(items) {
    const groups = new Map();
    for (const item of items) {
      const regionKey = (item.region && item.region.trim()) || '기타';
      const [lat, lng] = getItemCoords(item);
      if (!groups.has(regionKey)) {
        groups.set(regionKey, { region: regionKey, items: [], sumLat: 0, sumLng: 0 });
      }
      const g = groups.get(regionKey);
      g.items.push(item);
      g.sumLat += lat;
      g.sumLng += lng;
    }
    return [...groups.values()].map((g) => ({
      region: g.region,
      count: g.items.length,
      lat: g.sumLat / g.items.length,
      lng: g.sumLng / g.items.length,
      items: g.items,
    }));
  }

  function zoomIntoCluster(cluster) {
    state.forceClusterMode = null;
    if (state.leafletMap && window.L) {
      if (cluster.items.length > 1) {
        const bounds = window.L.latLngBounds(cluster.items.map((it) => getItemCoords(it)));
        state.leafletMap.fitBounds(bounds, { padding: [70, 70], maxZoom: 12 });
        if (state.leafletMap.getZoom() <= 9) {
          state.leafletMap.setView([cluster.lat, cluster.lng], 11, { animate: true });
        }
      } else {
        state.leafletMap.setView([cluster.lat, cluster.lng], 12, { animate: true });
      }
      updateClusterToggleUI();
      renderMapPins();
      return;
    }
    const [xPct, yPct] = coordsToOfflinePercent(cluster.lat, cluster.lng);
    const wrap = document.getElementById('offlineMapWrap');
    if (wrap) {
      const scale = 1.9;
      state.offlineMapState.scale = scale;
      state.offlineMapState.tx = wrap.clientWidth * 0.5 - (wrap.clientWidth * (xPct / 100)) * scale;
      state.offlineMapState.ty = wrap.clientHeight * 0.5 - (wrap.clientHeight * (yPct / 100)) * scale;
      applyOfflineTransform();
    }
    updateClusterToggleUI();
    renderMapPins();
  }

  function coordsToOfflinePercent(lat, lng) {
    const xPct = ((lng - KOREA_BOUNDS.minLng) / (KOREA_BOUNDS.maxLng - KOREA_BOUNDS.minLng)) * 84 + 8;
    const yPct = ((KOREA_BOUNDS.maxLat - lat) / (KOREA_BOUNDS.maxLat - KOREA_BOUNDS.minLat)) * 84 + 8;
    return [Math.max(4, Math.min(96, xPct)), Math.max(4, Math.min(96, yPct))];
  }

  function renderMapPins() {
    const items = state.properties || [];
    const clusterMode = shouldShowClusters();
    updateClusterToggleUI();
    el.mapResultCount.textContent = `표시 물건 ${items.length.toLocaleString('ko-KR')}건${clusterMode ? ' · 클러스터' : ''}`;

    if (state.leafletMap && state.leafletMarkersLayer && window.L) {
      state.leafletMarkersLayer.clearLayers();

      if (clusterMode) {
        const clusters = buildRegionClusters(items);
        for (const c of clusters) {
          const icon = window.L.divIcon({
            className: 'madang-cluster-wrapper',
            html: `<div class="madang-cluster-badge" title="${escapeHtml(c.region)} ${c.count}건 확대 보기">
              <span>${escapeHtml(c.region)}</span>
              <span class="cluster-count-pill">${c.count}건</span>
            </div>`,
            iconSize: [110, 36],
            iconAnchor: [55, 18],
          });
          const marker = window.L.marker([c.lat, c.lng], { icon });
          marker.on('click', () => zoomIntoCluster(c));
          marker.addTo(state.leafletMarkersLayer);
        }
        return;
      }

      for (const item of items) {
        const [lat, lng] = getItemCoords(item);
        const isSelected = item.id === state.mapSelectedId;
        const icon = window.L.divIcon({
          className: 'madang-pin-wrapper',
          html: buildMadangPinHtml(item, isSelected),
          iconSize: [104, 64],
          iconAnchor: [52, 64],
        });
        const marker = window.L.marker([lat, lng], {
          icon,
          zIndexOffset: isSelected ? 1000 : 0,
        });
        marker.on('click', () => {
          state.mapSelectedId = item.id;
          renderMapPins();
          renderMapPreviewCard(item);
        });
        marker.addTo(state.leafletMarkersLayer);
      }
      return;
    }

    // Offline SVG pins layer
    const pinsLayer = document.getElementById('offlinePinsLayer');
    if (!pinsLayer) return;

    if (clusterMode) {
      const clusters = buildRegionClusters(items);
      pinsLayer.innerHTML = clusters.map((c, idx) => {
        const [xPct, yPct] = coordsToOfflinePercent(c.lat, c.lng);
        return `
          <div class="offline-pin-anchor" style="left:${xPct.toFixed(2)}%; top:${yPct.toFixed(2)}%; z-index:20;">
            <div class="madang-cluster-badge" data-cluster-idx="${idx}">
              <span>${escapeHtml(c.region)}</span>
              <span class="cluster-count-pill">${c.count}건</span>
            </div>
          </div>
        `;
      }).join('');

      pinsLayer.querySelectorAll('.madang-cluster-badge[data-cluster-idx]').forEach((badgeEl) => {
        badgeEl.addEventListener('click', (e) => {
          e.stopPropagation();
          const c = clusters[Number(badgeEl.dataset.clusterIdx)];
          if (c) zoomIntoCluster(c);
        });
      });
      return;
    }

    pinsLayer.innerHTML = items.map((item) => {
      const [lat, lng] = getItemCoords(item);
      const [xPct, yPct] = coordsToOfflinePercent(lat, lng);
      const isSelected = item.id === state.mapSelectedId;
      return `
        <div class="offline-pin-anchor" style="left:${xPct.toFixed(2)}%; top:${yPct.toFixed(2)}%; z-index:${isSelected ? 50 : 10};">
          ${buildMadangPinHtml(item, isSelected)}
        </div>
      `;
    }).join('');

    pinsLayer.querySelectorAll('.madang-pin[data-pin-id]').forEach((pinEl) => {
      pinEl.addEventListener('click', (e) => {
        e.stopPropagation();
        const id = Number(pinEl.dataset.pinId);
        const found = items.find((p) => p.id === id);
        if (!found) return;
        state.mapSelectedId = id;
        renderMapPins();
        renderMapPreviewCard(found);
      });
    });
  }

  function renderMapPreviewCard(item) {
    if (!item) {
      el.mapPreviewCard.classList.add('hidden');
      el.mapPreviewCard.innerHTML = '';
      return;
    }
    const grade = item.signal_grade || 'C';
    const score = Number(item.signal_score ?? 0);
    const rate = calcMinRate(item.min_price, item.appraisal_price);
    const dday = calcDday(item.sale_date);
    const isFav = Boolean(item.is_favorite);
    const rights = Array.isArray(item.special_rights) ? item.special_rights : [];
    const attrTags = Array.isArray(item.attribute_tags) ? item.attribute_tags : [];

    el.mapPreviewCard.classList.remove('hidden');
    el.mapPreviewCard.innerHTML = `
      <div class="map-preview-top">
        <div class="map-preview-badges">
          <span class="grade-badge grade-${escapeHtml(grade)}">${escapeHtml(grade)}등급 · ${score}점</span>
          <span class="source-badge ${(item.source || '').includes('온비드') ? 'onbid' : ''}">${escapeHtml(item.source || '대법원경매')}</span>
          <span class="case-type">${escapeHtml(item.case_number || '')}</span>
        </div>
        <button type="button" id="btnCloseMapPreview" class="icon-btn" aria-label="미리보기 닫기" style="font-size:18px; padding:2px 6px;">&times;</button>
      </div>

      <h3 class="map-preview-title">${escapeHtml(item.address || item.title || '주소 미기재')}</h3>
      <div class="map-preview-sub">${escapeHtml(item.property_type || '기타')} · ${escapeHtml(formatAreaLine(item.land_area_m2, item.building_area_m2))}</div>

      <div class="map-preview-prices">
        <span class="map-preview-min">최저 ${escapeHtml(formatKRW(item.min_price))}</span>
        ${rate ? `<span class="ratio-pill">${rate}%</span>` : ''}
        ${dday ? `<span class="pin-badge dday">${escapeHtml(dday)}</span>` : ''}
        <span class="map-preview-app">감정 ${escapeHtml(formatKRWShort(item.appraisal_price))}</span>
      </div>

      <div class="info-tags" style="margin-top:0;">
        ${rights.slice(0, 3).map((r) => `<span class="right-tag ${getRightCategoryClass(getRightMeta(r).category)}">${escapeHtml(r)}</span>`).join('')}
        ${attrTags.slice(0, 3).map((t) => `<span class="attr-tag">${escapeHtml(t)}</span>`).join('')}
      </div>

      <div class="map-preview-actions">
        <button type="button" id="btnMapPreviewDetail" class="btn btn-primary btn-sm">상세보기 →</button>
        <button type="button" id="btnMapPreviewFav" class="btn btn-outline btn-sm">${isFav ? '❤️' : '🤍'}</button>
      </div>
    `;

    const btnClose = document.getElementById('btnCloseMapPreview');
    if (btnClose) {
      btnClose.addEventListener('click', () => {
        state.mapSelectedId = null;
        renderMapPreviewCard(null);
        renderMapPins();
      });
    }
    const btnDetail = document.getElementById('btnMapPreviewDetail');
    if (btnDetail) {
      btnDetail.addEventListener('click', () => selectProperty(item.id));
    }
    const btnFav = document.getElementById('btnMapPreviewFav');
    if (btnFav) {
      btnFav.addEventListener('click', () => toggleFavoriteProperty(item.id));
    }
  }

  function fitMapToProperties() {
    const items = state.properties || [];
    if (state.leafletMap && window.L) {
      if (!items.length) {
        state.leafletMap.setView([36.8, 127.5], 7);
        return;
      }
      const coords = items.map((it) => getItemCoords(it));
      const bounds = window.L.latLngBounds(coords);
      state.leafletMap.fitBounds(bounds, { padding: [70, 70], maxZoom: 13 });
      return;
    }
    state.offlineMapState.scale = 1;
    state.offlineMapState.tx = 0;
    state.offlineMapState.ty = 0;
    applyOfflineTransform();
  }

  function jumpMapToRegion(regionKey) {
    const preset = REGION_PRESETS[regionKey];
    if (!preset) return;
    state.forceClusterMode = null;
    if (state.leafletMap) {
      state.leafletMap.flyTo([preset.lat, preset.lng], preset.zoom, { duration: 0.6 });
      return;
    }
    const [xPct, yPct] = coordsToOfflinePercent(preset.lat, preset.lng);
    const wrap = document.getElementById('offlineMapWrap');
    if (!wrap) return;
    const scale = 1.8;
    state.offlineMapState.scale = scale;
    state.offlineMapState.tx = wrap.clientWidth * 0.5 - (wrap.clientWidth * (xPct / 100)) * scale;
    state.offlineMapState.ty = wrap.clientHeight * 0.5 - (wrap.clientHeight * (yPct / 100)) * scale;
    applyOfflineTransform();
    renderMapPins();
  }

  function focusPropertyOnMap(propId) {
    const item = (state.properties || []).find((p) => p.id === propId) || state.selectedDetail;
    if (!item) return;
    state.forceClusterMode = false;
    state.mapSelectedId = item.id;
    const [lat, lng] = getItemCoords(item);
    if (state.leafletMap) {
      state.leafletMap.setView([lat, lng], 14, { animate: true });
    } else {
      const [xPct, yPct] = coordsToOfflinePercent(lat, lng);
      const wrap = document.getElementById('offlineMapWrap');
      if (wrap) {
        const scale = 2.0;
        state.offlineMapState.scale = scale;
        state.offlineMapState.tx = wrap.clientWidth * 0.5 - (wrap.clientWidth * (xPct / 100)) * scale;
        state.offlineMapState.ty = wrap.clientHeight * 0.5 - (wrap.clientHeight * (yPct / 100)) * scale;
        applyOfflineTransform();
      }
    }
    renderMapPins();
    renderMapPreviewCard(item);
  }

  /* ------------------------------------------------------------------------
     Madang-Style Left Slide-in Map Filter Drawer & Saved Presets
     ------------------------------------------------------------------------ */

  function formatManRangeLabel(minMan, maxMan, capMan) {
    const lo = Number(minMan || 0);
    const hi = Number(maxMan || 0);
    if (lo <= 0 && (hi <= 0 || hi >= capMan)) return '전체';
    const fmt = (m) => (m >= 10000 ? `${(m / 10000).toFixed(m % 10000 === 0 ? 0 : 1)}억` : `${m.toLocaleString('ko-KR')}만`);
    const left = lo > 0 ? fmt(lo) : '0원';
    const right = hi > 0 && hi < capMan ? fmt(hi) : '15억+';
    return `${left} ~ ${right}`;
  }

  function formatPyRangeLabel(minPy, maxPy, capPy) {
    const lo = Number(minPy || 0);
    const hi = Number(maxPy || 0);
    if (lo <= 0 && (hi <= 0 || hi >= capPy)) return '전체';
    const left = lo > 0 ? `${lo}평` : '0평';
    const right = hi > 0 && hi < capPy ? `${hi}평` : `${capPy}평+`;
    return `${left} ~ ${right}`;
  }

  function updateDrawerRangeLabels() {
    el.mfMinPriceLabel.textContent = formatManRangeLabel(el.mfMinPriceInput.value, el.mfMaxPriceInput.value, 150000);
    el.mfAppraisalLabel.textContent = formatManRangeLabel(el.mfMinAppraisalInput.value, el.mfMaxAppraisalInput.value, 150000);
    el.mfLandLabel.textContent = formatPyRangeLabel(el.mfMinLandInput.value, el.mfMaxLandInput.value, 225);
    el.mfBldgLabel.textContent = formatPyRangeLabel(el.mfMinBldgInput.value, el.mfMaxBldgInput.value, 225);
  }

  function updateMapFilterBadge() {
    if (!el.mapFilterBadge) return;
    let count = 0;
    if (state.usageGroup) count += 1;
    if (state.failFilter !== '') count += 1;
    if (state.minPrice || state.maxPrice) count += 1;
    if (state.minAppraisal || state.maxAppraisal) count += 1;
    if (state.minLandPy || state.maxLandPy) count += 1;
    if (state.minBldgPy || state.maxBldgPy) count += 1;
    if (state.grades) count += 1;
    if (state.requireRoadAccess) count += 1;
    if (state.farmlandCert) count += 1;
    if (state.shareFilter && state.shareFilter !== 'all') count += 1;
    if (state.specialRight) count += 1;

    el.mapFilterBadge.textContent = String(count);
    el.mapFilterBadge.classList.toggle('hidden', count === 0);
  }

  function syncMapFilterDrawerFromState() {
    el.mfUsageGroup.querySelectorAll('button[data-usage]').forEach((b) => {
      b.classList.toggle('active', b.dataset.usage === state.usageGroup);
    });
    el.mfFailGroup.querySelectorAll('button[data-fail]').forEach((b) => {
      b.classList.toggle('active', b.dataset.fail === state.failFilter);
    });

    const minPMan = state.minPrice ? Math.round(Number(state.minPrice) / 10000) : '';
    const maxPMan = state.maxPrice ? Math.round(Number(state.maxPrice) / 10000) : '';
    el.mfMinPriceInput.value = minPMan;
    el.mfMaxPriceInput.value = maxPMan;
    el.mfMinPriceSlider.value = minPMan || 0;
    el.mfMaxPriceSlider.value = maxPMan || 150000;

    const minAMan = state.minAppraisal ? Math.round(Number(state.minAppraisal) / 10000) : '';
    const maxAMan = state.maxAppraisal ? Math.round(Number(state.maxAppraisal) / 10000) : '';
    el.mfMinAppraisalInput.value = minAMan;
    el.mfMaxAppraisalInput.value = maxAMan;
    el.mfMinAppraisalSlider.value = minAMan || 0;
    el.mfMaxAppraisalSlider.value = maxAMan || 150000;

    el.mfMinLandInput.value = state.minLandPy || '';
    el.mfMaxLandInput.value = state.maxLandPy || '';
    el.mfMinLandSlider.value = state.minLandPy || 0;
    el.mfMaxLandSlider.value = state.maxLandPy || 225;

    el.mfMinBldgInput.value = state.minBldgPy || '';
    el.mfMaxBldgInput.value = state.maxBldgPy || '';
    el.mfMinBldgSlider.value = state.minBldgPy || 0;
    el.mfMaxBldgSlider.value = state.maxBldgPy || 225;

    el.mfGradeAB.checked = state.grades === 'A,B';
    el.mfRequireRoad.checked = Boolean(state.requireRoadAccess);
    el.mfFarmlandCert.value = state.farmlandCert || '';
    el.mfShareFilter.value = state.shareFilter || 'all';
    el.mfSpecialRight.value = state.specialRight || '';

    updateDrawerRangeLabels();
    renderSavedMapPresets();
  }

  function readDrawerDraftFilters() {
    const activeUsageBtn = el.mfUsageGroup.querySelector('button.active');
    const activeFailBtn = el.mfFailGroup.querySelector('button.active');
    const minP = Number(el.mfMinPriceInput.value || 0);
    const maxP = Number(el.mfMaxPriceInput.value || 0);
    const minA = Number(el.mfMinAppraisalInput.value || 0);
    const maxA = Number(el.mfMaxAppraisalInput.value || 0);
    const minL = Number(el.mfMinLandInput.value || 0);
    const maxL = Number(el.mfMaxLandInput.value || 0);
    const minB = Number(el.mfMinBldgInput.value || 0);
    const maxB = Number(el.mfMaxBldgInput.value || 0);

    return {
      usageGroup: activeUsageBtn ? (activeUsageBtn.dataset.usage || '') : '',
      failFilter: activeFailBtn ? (activeFailBtn.dataset.fail || '') : '',
      minPrice: minP > 0 ? String(minP * 10000) : '',
      maxPrice: maxP > 0 && maxP < 150000 ? String(maxP * 10000) : '',
      minAppraisal: minA > 0 ? String(minA * 10000) : '',
      maxAppraisal: maxA > 0 && maxA < 150000 ? String(maxA * 10000) : '',
      minLandPy: minL > 0 ? String(minL) : '',
      maxLandPy: maxL > 0 && maxL < 225 ? String(maxL) : '',
      minBldgPy: minB > 0 ? String(minB) : '',
      maxBldgPy: maxB > 0 && maxB < 225 ? String(maxB) : '',
      grades: el.mfGradeAB.checked ? 'A,B' : '',
      requireRoadAccess: Boolean(el.mfRequireRoad.checked),
      farmlandCert: el.mfFarmlandCert.value || '',
      shareFilter: el.mfShareFilter.value || 'all',
      specialRight: el.mfSpecialRight.value || '',
    };
  }

  function applyFiltersObjectToState(f) {
    state.usageGroup = f.usageGroup || '';
    state.failFilter = f.failFilter || '';
    state.minPrice = f.minPrice || '';
    state.maxPrice = f.maxPrice || '';
    state.minAppraisal = f.minAppraisal || '';
    state.maxAppraisal = f.maxAppraisal || '';
    state.minLandPy = f.minLandPy || '';
    state.maxLandPy = f.maxLandPy || '';
    state.minBldgPy = f.minBldgPy || '';
    state.maxBldgPy = f.maxBldgPy || '';
    state.grades = f.grades || '';
    state.requireRoadAccess = Boolean(f.requireRoadAccess);
    state.farmlandCert = f.farmlandCert || '';
    state.shareFilter = f.shareFilter || 'all';
    state.specialRight = f.specialRight || '';

    // Sync main search toolbar selects
    el.gradeSelect.value = state.grades;
    syncToggleABButton();
    el.farmlandCertSelect.value = state.farmlandCert;
    el.shareFilterSelect.value = state.shareFilter;
    el.maxPriceSelect.value = ['100000000', '200000000', '300000000', '500000000'].includes(state.maxPrice) ? state.maxPrice : '';
    syncRightChipsUI();
    syncMapQuickFilterPills();
    updateMapFilterBadge();
  }

  function openMapFilterDrawer() {
    syncMapFilterDrawerFromState();
    el.mapFilterDrawer.classList.remove('hidden');
  }

  function closeMapFilterDrawer() {
    el.mapFilterDrawer.classList.add('hidden');
  }

  function resetMapFilterDrawerUI() {
    el.mfUsageGroup.querySelectorAll('button[data-usage]').forEach((b) => b.classList.toggle('active', b.dataset.usage === ''));
    el.mfFailGroup.querySelectorAll('button[data-fail]').forEach((b) => b.classList.toggle('active', b.dataset.fail === ''));
    el.mfMinPriceInput.value = '';
    el.mfMaxPriceInput.value = '';
    el.mfMinPriceSlider.value = 0;
    el.mfMaxPriceSlider.value = 150000;
    el.mfMinAppraisalInput.value = '';
    el.mfMaxAppraisalInput.value = '';
    el.mfMinAppraisalSlider.value = 0;
    el.mfMaxAppraisalSlider.value = 150000;
    el.mfMinLandInput.value = '';
    el.mfMaxLandInput.value = '';
    el.mfMinLandSlider.value = 0;
    el.mfMaxLandSlider.value = 225;
    el.mfMinBldgInput.value = '';
    el.mfMaxBldgInput.value = '';
    el.mfMinBldgSlider.value = 0;
    el.mfMaxBldgSlider.value = 225;
    el.mfGradeAB.checked = false;
    el.mfRequireRoad.checked = false;
    el.mfFarmlandCert.value = '';
    el.mfShareFilter.value = 'all';
    el.mfSpecialRight.value = '';
    updateDrawerRangeLabels();
  }

  function getSavedMapPresets() {
    try {
      const raw = localStorage.getItem(MAP_PRESETS_STORAGE_KEY);
      const parsed = raw ? JSON.parse(raw) : [];
      return Array.isArray(parsed) ? parsed : [];
    } catch {
      return [];
    }
  }

  function saveSavedMapPresets(list) {
    try {
      localStorage.setItem(MAP_PRESETS_STORAGE_KEY, JSON.stringify(list));
    } catch {
      // Ignore storage quota errors
    }
  }

  function buildPresetAutoName(f) {
    const parts = [];
    if (f.usageGroup) parts.push(f.usageGroup);
    if (f.maxPrice) parts.push(`${formatKRWShort(f.maxPrice)}↓`);
    if (f.farmlandCert === 'false') parts.push('농취증불요');
    if (f.shareFilter === 'exclude_share') parts.push('지분제외');
    if (f.grades === 'A,B') parts.push('A~B');
    if (f.failFilter) parts.push(`유찰${f.failFilter}`);
    if (f.specialRight) parts.push(f.specialRight);
    return parts.length ? parts.slice(0, 3).join('·') : `내 필터 #${getSavedMapPresets().length + 1}`;
  }

  function renderSavedMapPresets() {
    if (!el.mapSavedPresets) return;
    const presets = getSavedMapPresets();
    if (!presets.length) {
      el.mapSavedPresets.innerHTML = '<span style="font-size:11.5px; color:var(--text-light);">저장된 필터가 없습니다.</span>';
      return;
    }
    el.mapSavedPresets.innerHTML = presets.map((p, idx) => `
      <span class="mf-preset-chip">
        <button type="button" class="mf-preset-apply" data-preset-idx="${idx}">${escapeHtml(p.name)}</button>
        <button type="button" class="mf-preset-del" data-preset-del="${idx}" aria-label="프리셋 삭제">&times;</button>
      </span>
    `).join('');
  }

  async function handleChecklistToggle(event) {
    const input = event.target;
    if (!input || input.type !== 'checkbox' || !state.selectedDetail) return;

    const idx = Number(input.dataset.idx);
    const prop = state.selectedDetail;
    const prevChecklist = (prop.checklist || []).map((c) => ({ ...c }));
    const nextChecklist = prevChecklist.map((c, i) => (i === idx ? { ...c, checked: input.checked } : c));

    const labelEl = input.closest('.checklist-item');
    if (labelEl) labelEl.classList.toggle('checked', input.checked);
    const doneCount = nextChecklist.filter((c) => c.checked).length;
    const progressEl = document.getElementById('checklistProgress');
    if (progressEl) progressEl.textContent = `${doneCount} / ${nextChecklist.length} 완료`;

    try {
      const updated = await apiFetch(`/api/properties/${prop.id}/checklist`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ checklist: nextChecklist }),
      });
      state.selectedDetail = updated && updated.id ? updated : { ...prop, checklist: nextChecklist };
      showToast('체크리스트가 저장되었습니다.', 'success');
    } catch (err) {
      input.checked = !input.checked;
      if (labelEl) labelEl.classList.toggle('checked', input.checked);
      showToast(`체크리스트 저장 실패: ${err.message}`, 'error');
    }
  }

  async function handleDeleteProperty(propId, caseNumber) {
    const ok = window.confirm(`[${caseNumber || propId}] 물건을 목록에서 삭제하시겠습니까?`);
    if (!ok) return;

    try {
      await apiFetch(`/api/properties/${propId}`, { method: 'DELETE' });
      showToast('물건이 삭제되었습니다.', 'success');
      state.selectedDetail = null;
      if (state.mapSelectedId === propId) {
        state.mapSelectedId = null;
        renderMapPreviewCard(null);
      }
      closeDetailPage();
      await Promise.all([loadStats(), loadProperties()]);
    } catch (err) {
      showToast(`삭제 실패: ${err.message}`, 'error');
    }
  }

  /* ------------------------------------------------------------------------
     Calendar View (GET /api/calendar?year=YYYY&month=MM)
     ------------------------------------------------------------------------ */

  function pad2(n) {
    return String(n).padStart(2, '0');
  }

  function getSavedSajuForCalendar() {
    try {
      const lastRaw = window.localStorage ? window.localStorage.getItem('auction_last_saju_input_v1') : '';
      if (lastRaw) {
        const obj = JSON.parse(lastRaw);
        if (obj && obj.birth_input) return obj;
      }
      const listRaw = window.localStorage ? window.localStorage.getItem('auction_saved_saju_profiles_v1') : '';
      if (listRaw) {
        const arr = JSON.parse(listRaw);
        if (Array.isArray(arr) && arr.length && arr[0].birth_input) return arr[0];
      }
    } catch { /* noop */ }
    return null;
  }

  function renderMainCalSajuBanner() {
    const bannerEl = document.getElementById('calSajuBanner');
    if (!bannerEl) return;
    const prof = getSavedSajuForCalendar();
    if (!prof) {
      bannerEl.innerHTML = `
        <div style="background:linear-gradient(90deg,#eef2ff,#f0fdf4);border:1.5px solid #a5b4fc;border-radius:12px;padding:11px 16px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
          <div style="font-size:12.8px;color:#1e293b;">
            <strong>🔮 내 사주 길일·흉일 &amp; 소유권이전 달력 연동</strong> — 사주맞춤땅에서 생년월일시를 1회만 입력·저장해 두시면 이 <strong>경매일정 달력</strong>에도 🟢낙찰대길·🔵소유권이전길일·🔴흉일이 자동 표시됩니다.
          </div>
          <button type="button" id="btnCalGoToSaju" class="btn btn-primary btn-sm" style="white-space:nowrap;">🔮 내 사주 입력하러 가기 →</button>
        </div>
      `;
      bannerEl.querySelector('#btnCalGoToSaju')?.addEventListener('click', () => switchTab('saju'));
      return;
    }
    const calLbl = prof.calendar === 'lunar_leap' ? '윤달' : (prof.calendar === 'lunar' ? '음력' : '양력');
    const sajuOn = state.calSajuOverlayEnabled !== false;
    const sum = state.calSajuData && state.calSajuData.summary;
    bannerEl.innerHTML = `
      <div style="background:linear-gradient(90deg,#ecfdf5,#eff6ff);border:1.5px solid #6ee7b7;border-radius:12px;padding:10px 16px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-size:12.6px;color:#0f172a;">
          <strong>🔮 내 사주 길일·흉일 연동 중:</strong>
          <span style="background:#fff;border:1px solid #86efac;color:#065f46;padding:2px 9px;border-radius:999px;font-weight:800;font-size:11.8px;">${escapeHtml(calLbl)} ${escapeHtml(prof.birth_input)} ${escapeHtml(prof.gender || '남')}</span>
          ${sum ? `<span style="font-size:11.8px;color:#334155;">이달 <strong style="color:#15803d;">🟢 낙찰대길 ${sum.best_bid_count}일</strong> · <strong style="color:#1d4ed8;">🔵 이전길일 ${sum.good_transfer_count}일</strong> · <strong style="color:#b91c1c;">🔴 흉일 ${sum.avoid_count}일</strong></span>` : ''}
        </div>
        <div style="display:flex;gap:6px;align-items:center;">
          <button type="button" id="btnToggleCalSajuOverlay" style="padding:5px 11px;border-radius:8px;border:1.5px solid ${sajuOn ? '#059669' : '#cbd5e1'};background:${sajuOn ? '#059669' : '#fff'};color:${sajuOn ? '#fff' : '#334155'};font-size:11.8px;font-weight:800;cursor:pointer;">${sajuOn ? '사주 표시 ON' : '사주 표시 OFF'}</button>
          <button type="button" id="btnCalOpenFullSajuCal" style="padding:5px 11px;border-radius:8px;border:1.5px solid #1d4ed8;background:#eff6ff;color:#1d4ed8;font-size:11.8px;font-weight:800;cursor:pointer;">📅 사주 맞춤 달력 크게 보기 →</button>
        </div>
      </div>
    `;
    bannerEl.querySelector('#btnToggleCalSajuOverlay')?.addEventListener('click', () => {
      state.calSajuOverlayEnabled = !(state.calSajuOverlayEnabled !== false);
      renderMainCalSajuBanner();
      renderCalendarGrid();
      renderCalendarBreakdown();
    });
    bannerEl.querySelector('#btnCalOpenFullSajuCal')?.addEventListener('click', () => {
      switchTab('saju');
      setTimeout(() => {
        if (window.SajuLandUI && typeof window.SajuLandUI.jumpToCalendarDate === 'function' && state.calSelectedDate) {
          window.SajuLandUI.jumpToCalendarDate(state.calSelectedDate, '');
        }
      }, 250);
    });
  }

  async function loadMainCalendarSajuOverlay() {
    const prof = getSavedSajuForCalendar();
    state.calSajuMap = {};
    state.calSajuData = null;
    renderMainCalSajuBanner();
    if (!prof || state.calSajuOverlayEnabled === false) return;
    try {
      const parts = String(prof.birth_input || '').trim().split(/\s+/).filter(Boolean);
      const bDate = (parts[0] || '').replace(/[^0-9]/g, '');
      const bTime = prof.unknown_time ? '' : (parts[1] || '').replace(/[^0-9]/g, '');
      const resp = await fetch('/api/saju/auction-calendar', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          birth_input: prof.birth_input || '',
          calendar: prof.calendar || 'solar',
          gender: prof.gender || '남',
          birth_date: bDate || null,
          birth_time: bTime || null,
          unknown_time: Boolean(prof.unknown_time),
          year: state.calYear,
          month: state.calMonth,
        }),
      });
      const res = await resp.json();
      if (resp.ok && res && res.ok && Array.isArray(res.days)) {
        state.calSajuData = res;
        const map = {};
        res.days.forEach((d) => { map[d.date] = d; });
        state.calSajuMap = map;
        renderMainCalSajuBanner();
        renderCalendarGrid();
        renderCalendarBreakdown();
      }
    } catch { /* ignore overlay error */ }
  }

  async function loadCalendar() {
    el.calMonthTitle.textContent = `${state.calYear}. ${pad2(state.calMonth)}`;
    renderMainCalSajuBanner();
    try {
      const data = await apiFetch(`/api/calendar?year=${state.calYear}&month=${state.calMonth}`);
      state.calData = data || { year: state.calYear, month: state.calMonth, days: {} };

      // Ensure selected date is inside current month if not already
      const prefix = `${state.calYear}-${pad2(state.calMonth)}-`;
      if (!state.calSelectedDate || !state.calSelectedDate.startsWith(prefix)) {
        const dayKeys = Object.keys(state.calData.days || {}).sort();
        if (TODAY_STR.startsWith(prefix)) {
          state.calSelectedDate = TODAY_STR;
        } else if (dayKeys.length > 0) {
          state.calSelectedDate = dayKeys[0];
        } else {
          state.calSelectedDate = `${prefix}01`;
        }
      }

      renderCalendarGrid();
      renderCalendarBreakdown();
      loadMainCalendarSajuOverlay();
    } catch (err) {
      el.calBreakdownList.innerHTML = `<div class="cal-empty">일정 조회 오류: ${escapeHtml(err.message)}</div>`;
      showToast(`경매일정 조회 실패: ${err.message}`, 'error');
    }
  }

  function renderCalendarGrid() {
    const year = state.calYear;
    const month = state.calMonth;
    const daysMap = (state.calData && state.calData.days) || {};
    const sajuOn = state.calSajuOverlayEnabled !== false;
    const sajuMap = sajuOn ? (state.calSajuMap || {}) : {};

    const firstDay = new Date(year, month - 1, 1);
    const startWeekday = firstDay.getDay(); // 0=Sun
    const daysInMonth = new Date(year, month, 0).getDate();
    const prevMonthDays = new Date(year, month - 1, 0).getDate();

    const cells = [];

    // Leading days from previous month
    for (let i = startWeekday - 1; i >= 0; i--) {
      cells.push({
        day: prevMonthDays - i,
        dateStr: null,
        otherMonth: true,
        weekday: (startWeekday - 1 - i),
      });
    }

    // Current month days
    for (let d = 1; d <= daysInMonth; d++) {
      const dateStr = `${year}-${pad2(month)}-${pad2(d)}`;
      const weekday = (startWeekday + d - 1) % 7;
      cells.push({
        day: d,
        dateStr,
        otherMonth: false,
        weekday,
      });
    }

    // Trailing days to complete last week
    let nextDay = 1;
    while (cells.length % 7 !== 0) {
      cells.push({
        day: nextDay++,
        dateStr: null,
        otherMonth: true,
        weekday: cells.length % 7,
      });
    }

    el.calDaysGrid.innerHTML = cells.map((cell) => {
      if (cell.otherMonth) {
        return `
          <div class="cal-day-cell other-month" aria-hidden="true">
            <span class="cal-day-num">${cell.day}</span>
          </div>
        `;
      }

      const info = daysMap[cell.dateStr];
      const total = info ? Number(info.total || 0) : 0;
      const isSelected = cell.dateStr === state.calSelectedDate;
      const isToday = cell.dateStr === TODAY_STR;
      const isHoliday = HOLIDAYS.has(cell.dateStr);
      const sd = sajuMap[cell.dateStr] || null;
      const sajuBg = sd
        ? (sd.day_grade === 'best_bid' ? 'background:#f0fdf4;' : (sd.day_grade === 'good_transfer' ? 'background:#eff6ff;' : (sd.day_grade === 'avoid' ? 'background:#fef2f2;' : '')))
        : '';
      const sajuDot = sd
        ? (sd.day_grade === 'best_bid' ? '🟢' : (sd.day_grade === 'good_transfer' ? '🔵' : (sd.day_grade === 'avoid' ? '🔴' : '🟡')))
        : '';
      const cls = [
        'cal-day-cell',
        cell.weekday === 0 ? 'is-sun' : '',
        cell.weekday === 6 ? 'is-sat' : '',
        isHoliday ? 'is-holiday' : '',
        isToday ? 'is-today' : '',
        isSelected ? 'selected' : '',
        total > 0 ? 'has-events' : '',
      ].filter(Boolean).join(' ');

      return `
        <button type="button" class="${cls}" data-date="${cell.dateStr}" role="gridcell" aria-selected="${isSelected}" style="${isSelected ? '' : sajuBg}min-height:74px;gap:2px;">
          <span class="cal-day-num">${cell.day}</span>
          ${sd ? `<span style="font-size:9.8px;font-weight:800;line-height:1.15;white-space:nowrap;color:${sd.day_grade === 'best_bid' ? '#15803d' : (sd.day_grade === 'good_transfer' ? '#1d4ed8' : (sd.day_grade === 'avoid' ? '#b91c1c' : '#92400e'))};">${sajuDot}${sd.day_grade === 'best_bid' ? '대길' : (sd.day_grade === 'good_transfer' ? '이전' : (sd.day_grade === 'avoid' ? '흉일' : '평'))} ${escapeHtml(sd.ganzhi)}</span>` : ''}
          ${total > 0 ? `<span class="cal-day-count">(${total})</span>` : '<span class="cal-day-count">&nbsp;</span>'}
        </button>
      `;
    }).join('');
  }

  function renderMainCalSajuDayCard(dateStr) {
    const card = document.getElementById('calSajuDayCard');
    if (!card) return;
    const sajuOn = state.calSajuOverlayEnabled !== false;
    const sd = sajuOn && state.calSajuMap ? state.calSajuMap[dateStr] : null;
    if (!sd) {
      card.innerHTML = '';
      return;
    }
    const isBest = sd.day_grade === 'best_bid';
    const isGood = sd.day_grade === 'good_transfer';
    const isAvoid = sd.day_grade === 'avoid';
    const bg = isBest ? '#ecfdf5' : (isGood ? '#eff6ff' : (isAvoid ? '#fef2f2' : '#fffbeb'));
    const bdr = isBest ? '#4ade80' : (isGood ? '#60a5fa' : (isAvoid ? '#f87171' : '#fcd34d'));
    const fg = isBest ? '#14532d' : (isGood ? '#1e3a8a' : (isAvoid ? '#991b1b' : '#78350f'));
    const tlCourt = sd.post_bid_timeline && sd.post_bid_timeline.court;
    const bestTrans = (tlCourt && tlCourt.best_transfer_days) ? tlCourt.best_transfer_days.slice(0, 3) : [];
    const avoidTrans = (tlCourt && tlCourt.avoid_transfer_days) ? tlCourt.avoid_transfer_days.slice(0, 3) : [];

    card.innerHTML = `
      <div style="background:${bg};border:1.5px solid ${bdr};border-radius:10px;padding:11px 13px;font-size:12px;color:#1e293b;">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;margin-bottom:5px;">
          <strong style="color:${fg};font-size:12.8px;">🔮 ${escapeHtml(sd.day_grade_label)} · 일진 ${escapeHtml(sd.ganzhi)}(${escapeHtml(sd.ganzhi_kr)})</strong>
          ${sd.lunar_date ? `<span style="font-size:11px;color:#475569;">${escapeHtml(sd.lunar_date)}</span>` : ''}
        </div>
        <div style="font-weight:700;color:${fg};margin-bottom:6px;">💡 ${escapeHtml(sd.action_guide)}</div>
        ${tlCourt ? `
          <div style="background:#ffffff;border:1px solid ${bdr};border-radius:8px;padding:8px 10px;margin-top:6px;">
            <div style="font-size:11.5px;font-weight:800;color:#1e3a8a;margin-bottom:4px;">🏛️ 이날 낙찰 시 잔금·소유권이전 최적 길일 (대법원 경매 기준 ${escapeHtml(tlCourt.payment_window_start)}~${escapeHtml(tlCourt.payment_window_end)})</div>
            <div style="display:flex;gap:5px;flex-wrap:wrap;margin-bottom:5px;">
              ${bestTrans.map((t, i) => `<span style="background:#eff6ff;border:1px solid #93c5fd;color:#1d4ed8;padding:2px 7px;border-radius:999px;font-size:11px;font-weight:700;">${i === 0 ? '🏆 ' : ''}${escapeHtml(t.date)}(${escapeHtml(t.weekday_kr)}·${escapeHtml(t.ganzhi)})</span>`).join('')}
            </div>
            ${avoidTrans.length ? `<div style="font-size:10.8px;color:#991b1b;">⚠️ 잔금·이전 회피 흉일: ${avoidTrans.map((a) => `${escapeHtml(a.date)}(${escapeHtml(a.weekday_kr)}·${escapeHtml(a.ganzhi)})`).join(', ')}</div>` : ''}
          </div>
        ` : ''}
      </div>
    `;
  }

  function renderCalendarBreakdown() {
    const dateStr = state.calSelectedDate;
    const daysMap = (state.calData && state.calData.days) || {};
    const dayInfo = daysMap[dateStr] || { total: 0, courts: {}, regions: {} };

    // Format date title e.g. "2026. 12. 28 (월) · 오늘"
    const parts = dateStr.split('-').map(Number);
    const dt = new Date(parts[0], (parts[1] || 1) - 1, parts[2] || 1);
    const wd = WEEKDAYS_KO[dt.getDay()] || '';
    const todaySuffix = dateStr === TODAY_STR ? ' · 오늘' : '';
    el.calSelectedDateTitle.textContent = `${parts[0]}. ${pad2(parts[1])}. ${pad2(parts[2])} (${wd})${todaySuffix}`;
    renderMainCalSajuDayCard(dateStr);

    const total = Number(dayInfo.total || 0);
    if (total === 0) {
      el.calBreakdownList.innerHTML = `
        <div class="cal-empty">선택한 날짜(${escapeHtml(formatSaleDate(dateStr))})에 예정된 매각기일이 없습니다.</div>
      `;
      return;
    }

    const isCourt = state.calMode === 'court';
    const breakdown = isCourt ? (dayInfo.courts || {}) : (dayInfo.regions || {});
    const entries = Object.entries(breakdown).sort((a, b) => Number(b[1]) - Number(a[1]));
    const allLabel = isCourt ? '법원전체' : '지역전체';

    el.calBreakdownList.innerHTML = `
      <button type="button" class="cal-breakdown-item is-all" data-cal-filter-type="all" data-cal-filter-val="">
        <span>${allLabel}</span>
        <span class="cal-item-right">
          <span class="cal-item-count">(${total})</span>
          <span class="cal-item-arrow">›</span>
        </span>
      </button>
      ${entries.map(([name, cnt]) => `
        <button
          type="button"
          class="cal-breakdown-item"
          data-cal-filter-type="${isCourt ? 'court' : 'region'}"
          data-cal-filter-val="${escapeHtml(name)}"
        >
          <span>${escapeHtml(name)}</span>
          <span class="cal-item-right">
            <span class="cal-item-count">(${Number(cnt)})</span>
            <span class="cal-item-arrow">›</span>
          </span>
        </button>
      `).join('')}
    `;
  }

  function applyCalendarDrilldown(filterType, filterVal) {
    // Reset conflicting search filters so calendar drill-down shows exact items cleanly
    state.nlQuery = '';
    el.nlSearchInput.value = '';
    state.parsedQuery = null;
    state.grades = '';
    el.gradeSelect.value = '';
    syncToggleABButton();
    state.specialRight = '';
    syncRightChipsUI();
    state.shareFilter = 'all';
    el.shareFilterSelect.value = 'all';
    state.farmlandCert = '';
    el.farmlandCertSelect.value = '';
    state.propertyType = '';
    el.propertyTypeSelect.value = '';
    state.maxPrice = '';
    el.maxPriceSelect.value = '';
    state.source = '';
    el.sourceSelect.value = '';

    state.saleDate = state.calSelectedDate;
    if (filterType === 'court') {
      state.courtName = filterVal;
      state.region = '';
      el.regionSelect.value = '';
    } else if (filterType === 'region') {
      state.courtName = '';
      state.region = filterVal;
      el.regionSelect.value = filterVal;
    } else {
      state.courtName = '';
      state.region = '';
      el.regionSelect.value = '';
    }

    switchTab('search');
  }

  /* ------------------------------------------------------------------------
     Dropbox Scan, File Upload & Onbid Sync
     ------------------------------------------------------------------------ */

  async function handleScanDropbox() {
    el.btnScanDropbox.disabled = true;
    const span = el.btnScanDropbox.querySelector('span');
    const origText = span.textContent;
    span.textContent = '스캔 중...';
    try {
      const res = await apiFetch('/api/dropbox/scan', { method: 'POST' });
      const scanned = res.scanned ?? 0;
      const imported = res.imported ?? 0;
      showToast(`경매_투입함 스캔 완료: ${scanned}개 확인 / ${imported}건 분석 반영`, 'success');
      await Promise.all([loadStats(), loadProperties()]);
    } catch (err) {
      showToast(`투입함 스캔 실패: ${err.message}`, 'error');
    } finally {
      el.btnScanDropbox.disabled = false;
      span.textContent = origText;
    }
  }

  function renderPdfUploadStatus(html, tone = 'info') {
    const box = el.pdfUploadStatusBox;
    if (!box) return;
    if (!html) {
      box.classList.add('hidden');
      box.innerHTML = '';
      return;
    }
    box.className = `pdf-upload-status is-${tone}`;
    box.innerHTML = html;
  }

  async function handleUploadFiles(fileList) {
    const files = Array.from(fileList || []).filter((f) => {
      const lower = f.name.toLowerCase();
      return lower.endsWith('.pdf') || lower.endsWith('.txt');
    });

    if (!files.length) {
      showToast('PDF 또는 TXT 파일만 업로드할 수 있습니다.', 'warning');
      return;
    }

    if (el.dropZone && el.dropZone.classList.contains('is-uploading')) {
      showToast('이전 PDF 분석이 진행 중입니다. 잠시만 기다려 주세요.', 'warning');
      return;
    }

    const pdfDrawer = document.getElementById('pdfUploadDrawer');
    if (pdfDrawer) pdfDrawer.classList.remove('hidden');
    if (el.dropZone) el.dropZone.classList.add('is-uploading');

    let lastImportedId = null;
    let successCount = 0;
    const summaryRows = [];

    try {
      for (let i = 0; i < files.length; i += 1) {
        const file = files[i];
        renderPdfUploadStatus(
          `<div class="pdf-status-line">⏳ <strong>(${i + 1}/${files.length}) 분석 중:</strong> ${escapeHtml(file.name)} <span class="pdf-status-sub">(텍스트 추출·스캔본 OCR 자동 확인 중...)</span></div>`,
          'loading'
        );

        const formData = new FormData();
        formData.append('file', file);
        try {
          const res = await apiFetch('/api/dropbox/upload', {
            method: 'POST',
            body: formData,
          });
          successCount += 1;
          const prop = res.property || res.item || res;
          const meta = res.meta || {};
          if (prop && prop.id) lastImportedId = prop.id;

          const docType = meta.doc_type || '서류';
          const charCount = Number(meta.char_count || 0);
          const linkLabel = meta.matched_existing
            ? `기존 물건 자동 연결(${meta.matched_count || 1}건)`
            : '신규 물건 등록';
          const ocrBadge = meta.used_ocr
            ? '<span class="pdf-pill pdf-pill-ocr">스캔 OCR</span>'
            : (meta.is_scanned && charCount < 20
              ? '<span class="pdf-pill pdf-pill-warn">스캔본 미추출</span>'
              : '');
          const photoBadge = Number(meta.extracted_photos || 0) > 0
            ? `<span class="pdf-pill">사진 ${meta.extracted_photos}장</span>`
            : '';
          const grade = (prop && prop.signal_grade) ? prop.signal_grade : '미분석';
          const caseNo = (prop && prop.case_number) ? prop.case_number : '';

          summaryRows.push(
            `<div class="pdf-status-item">` +
              `<span class="pdf-status-ok">✅</span> ` +
              `<strong>${escapeHtml(file.name)}</strong> ` +
              `<span class="pdf-pill">${escapeHtml(docType)}</span>` +
              `<span class="pdf-pill">${charCount.toLocaleString()}자</span>` +
              `${ocrBadge}${photoBadge}` +
              `<span class="pdf-status-sub">→ ${escapeHtml(linkLabel)}${caseNo ? ` · ${escapeHtml(caseNo)}` : ''} · 등급 <strong>${escapeHtml(grade)}</strong></span>` +
            `</div>`
          );
        } catch (err) {
          summaryRows.push(
            `<div class="pdf-status-item is-err">` +
              `<span>❌</span> <strong>${escapeHtml(file.name)}</strong> ` +
              `<span class="pdf-status-sub">실패: ${escapeHtml(err.message || '오류')}</span>` +
            `</div>`
          );
          showToast(`${file.name} 업로드 실패: ${err.message}`, 'error');
        }
      }

      if (summaryRows.length > 0) {
        const tone = successCount === files.length ? 'success' : (successCount > 0 ? 'warning' : 'error');
        renderPdfUploadStatus(
          `<div class="pdf-status-head">` +
            `<span>📄 서류 분석 결과 (${successCount}/${files.length}건 완료)</span>` +
            `<button type="button" class="pdf-status-close" aria-label="결과 닫기">×</button>` +
          `</div>` +
          `<div class="pdf-status-list">${summaryRows.join('')}</div>`,
          tone
        );
        const closeBtn = el.pdfUploadStatusBox && el.pdfUploadStatusBox.querySelector('.pdf-status-close');
        if (closeBtn) {
          closeBtn.addEventListener('click', () => renderPdfUploadStatus(''));
        }
      }

      if (successCount > 0) {
        showToast(`${successCount}개 서류 분석 완료! 목록에 반영되었습니다.`, 'success');
        await Promise.all([loadStats(), loadProperties()]);
        if (lastImportedId) {
          selectProperty(lastImportedId);
        }
      }
    } finally {
      if (el.dropZone) el.dropZone.classList.remove('is-uploading');
      if (el.fileInput) el.fileInput.value = '';
    }
  }

  async function handleSyncOnbid() {
    el.btnSyncOnbid.disabled = true;
    const span = el.btnSyncOnbid.querySelector('span');
    const origText = span.textContent;
    span.textContent = '수집 중...';
    try {
      const res = await apiFetch('/api/onbid/sync', { method: 'POST' });
      const imported = res.imported ?? res.count ?? 0;
      const modeLabel = res.mode === 'live' ? '실제 API' : '데모 샘플';
      showToast(`온비드 공매(${modeLabel}) ${imported}건 수집·분석 완료`, 'success');
      await Promise.all([loadStats(), loadProperties()]);
    } catch (err) {
      showToast(`온비드 수집 실패: ${err.message}`, 'error');
    } finally {
      el.btnSyncOnbid.disabled = false;
      span.textContent = origText;
    }
  }

  /* ------------------------------------------------------------------------
     Real-Time Auto-Watch Status/Toggle & Direct PDF URL Import
     ------------------------------------------------------------------------ */

  function renderAutoWatchUI() {
    if (!el.btnAutoWatchToggle || !el.autoWatchLabel) return;
    const on = Boolean(state.autoWatch.watchDownloads);
    el.btnAutoWatchToggle.classList.toggle('is-downloads-on', on);
    el.btnAutoWatchToggle.setAttribute('aria-pressed', String(on));
    el.autoWatchLabel.textContent = on
      ? '자동수집 ON (투입함+다운로드)'
      : '투입함 자동감시 (다운로드 감시 켜기)';
  }

  async function pollWatcherStatus() {
    try {
      const data = await apiFetch('/api/watcher/status');
      if (!data || typeof data !== 'object') return;
      const prevTotal = state.autoWatch.totalAutoImported;
      const nextTotal = Number(data.total_auto_imported || 0);

      state.autoWatch.running = Boolean(data.running);
      state.autoWatch.watchDownloads = Boolean(data.watch_downloads);
      renderAutoWatchUI();

      if (state.autoWatch.initialized && nextTotal > prevTotal) {
        const events = Array.isArray(data.recent_events) ? data.recent_events : [];
        let latest = null;
        if (events.length) {
          latest = events.reduce((best, cur) => {
            if (!best) return cur;
            return String(cur.timestamp || '') >= String(best.timestamp || '') ? cur : best;
          }, null);
        }
        const fname = (latest && latest.filename) || '새 서류';
        const caseNo = (latest && latest.case_number) || '';
        const photos = Number((latest && latest.extracted_photos) || 0);
        const caseTag = caseNo ? `[${caseNo}] ` : '';
        const photoTag = photos > 0 ? ` (사진 ${photos}장 추출)` : '';
        showToast(`자동 업로드 완료: ${caseTag}${fname}${photoTag}`, 'success');
        await Promise.all([loadStats(), loadProperties()]);
        // Auto-refresh currently open detail view & PDF viewer modal immediately!
        if (state.detailOpen && state.selectedId) {
          try {
            const refreshed = await apiFetch(`/api/properties/${state.selectedId}`);
            if (refreshed && refreshed.id) {
              state.selectedDetail = refreshed;
              renderPropertyDetail(refreshed);
              if (state.lightbox.open && state.lightbox.propId === refreshed.id) {
                state.lightbox.prop = refreshed;
                state.lightbox.photos = getPropertyPhotos(refreshed);
                renderLightbox();
              }
            }
          } catch {
            // Non-fatal
          }
        }
      }

      state.autoWatch.totalAutoImported = nextTotal;
      state.autoWatch.initialized = true;
    } catch {
      // Silent ignore during light background polling
    }
  }

  async function handleToggleAutoWatch() {
    if (!el.btnAutoWatchToggle) return;
    const nextVal = !state.autoWatch.watchDownloads;
    el.btnAutoWatchToggle.disabled = true;
    try {
      const data = await apiFetch('/api/watcher/config', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ watch_downloads: nextVal }),
      });
      state.autoWatch.watchDownloads = Boolean(data && data.watch_downloads);
      if (data && typeof data.total_auto_imported === 'number') {
        state.autoWatch.totalAutoImported = data.total_auto_imported;
      }
      renderAutoWatchUI();
      if (state.autoWatch.watchDownloads) {
        showToast('다운로드 폴더 자동감시 ON — 대법원·온비드에서 PDF를 내려받으면 3초 안에 자동 등록됩니다!', 'success');
      } else {
        showToast('다운로드 폴더 자동감시 OFF — 경매_투입함 폴더만 실시간 자동감시합니다.', 'info');
      }
    } catch (err) {
      showToast(`자동감시 설정 변경 실패: ${err.message}`, 'error');
    } finally {
      el.btnAutoWatchToggle.disabled = false;
    }
  }

  async function handleFetchPdfUrl(e) {
    if (e) e.preventDefault();
    if (!el.pdfUrlInput || !el.btnFetchPdfUrl) return;
    const url = String(el.pdfUrlInput.value || '').trim();
    if (!url || !/^https?:\/\//i.test(url)) {
      showToast('http:// 또는 https://로 시작하는 PDF 링크(URL)를 입력해 주세요.', 'warning');
      el.pdfUrlInput.focus();
      return;
    }

    const origText = el.btnFetchPdfUrl.textContent;
    el.btnFetchPdfUrl.disabled = true;
    el.pdfUrlInput.disabled = true;
    el.btnFetchPdfUrl.textContent = '가져오는 중...';

    try {
      const res = await apiFetch('/api/dropbox/fetch-url', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url }),
      });
      const prop = (res && (res.property || res.item)) || res || {};
      const caseNo = res.case_number || prop.case_number || '';
      const photoCount = Number(
        res.extracted_photos
        ?? res.photo_count
        ?? (Array.isArray(prop.photos) ? prop.photos.length : 0)
      );
      el.pdfUrlInput.value = '';
      const caseLabel = caseNo ? ` [${caseNo}]` : '';
      showToast(`PDF URL 등록 완료${caseLabel} — 사진 ${photoCount}장 자동 추출 및 목록 반영!`, 'success');
      await Promise.all([loadStats(), loadProperties()]);
    } catch (err) {
      showToast(`PDF URL 가져오기 실패: ${err.message}`, 'error');
    } finally {
      el.btnFetchPdfUrl.disabled = false;
      el.pdfUrlInput.disabled = false;
      el.btnFetchPdfUrl.textContent = origText;
    }
  }

  /* ------------------------------------------------------------------------
     Settings Modal
     ------------------------------------------------------------------------ */

  async function openSettingsModal() {
    el.settingsModal.classList.remove('hidden');
    el.inputGeminiKey.value = '';
    el.inputOnbidKey.value = '';
    const inputVworld = document.getElementById('inputVworldKey');
    const inputKakaoMapKey = document.getElementById('inputKakaoMapKey');
    const inputSeoul = document.getElementById('inputSeoulKey');
    const inputMadangs = document.getElementById('inputMadangsKey');
    const inputMadangsRegions = document.getElementById('inputMadangsRegions');
    const inputMadangsMax = document.getElementById('inputMadangsMaxItems');
    const badgeVworld = document.getElementById('badgeVworldStatus');
    const badgeKakaoStatus = document.getElementById('badgeKakaoStatus');
    const badgeSeoul = document.getElementById('badgeSeoulStatus');
    const badgeMadangs = document.getElementById('badgeMadangsStatus');
    if (inputVworld) inputVworld.value = '';
    if (inputKakaoMapKey) inputKakaoMapKey.value = '';
    if (inputSeoul) inputSeoul.value = '';
    if (inputMadangs) inputMadangs.value = '';

    try {
      const data = await apiFetch('/api/settings');
      const hasGemini = Boolean(data.has_gemini_key);
      const hasOnbid = Boolean(data.has_onbid_key);
      const hasVworld = Boolean(data.has_vworld_key);
      const hasKakao = Boolean(
        data.has_kakao_map_js_key || data.has_kakao_key || data.kakao_map_js_key_masked || data.kakao_map_key_masked
      );
      const hasSeoul = Boolean(data.has_seoul_key);
      const hasMadangs = Boolean(data.has_madangs_key);

      el.badgeGeminiStatus.textContent = hasGemini ? `등록됨 (${data.gemini_api_key_masked || '****'})` : '미등록';
      el.badgeGeminiStatus.className = `status-pill ${hasGemini ? 'status-on' : 'status-off'}`;

      el.badgeOnbidStatus.textContent = hasOnbid ? `등록됨 (${data.onbid_api_key_masked || '****'})` : '미등록 (데모 모드)';
      el.badgeOnbidStatus.className = `status-pill ${hasOnbid ? 'status-on' : 'status-off'}`;

      if (badgeVworld) {
        badgeVworld.textContent = hasVworld ? `등록됨 (${data.vworld_api_key_masked || '****'})` : '미등록';
        badgeVworld.className = `status-pill ${hasVworld ? 'status-on' : 'status-off'}`;
      }
      if (badgeKakaoStatus) {
        const kakaoMask = data.kakao_map_js_key_masked || data.kakao_map_key_masked || '****';
        badgeKakaoStatus.textContent = hasKakao ? `등록됨 (${kakaoMask})` : '미등록';
        badgeKakaoStatus.className = `status-pill ${hasKakao ? 'status-on' : 'status-off'}`;
      }
      if (badgeSeoul) {
        badgeSeoul.textContent = hasSeoul ? `등록됨 (${data.seoul_api_key_masked || '****'})` : '미등록';
        badgeSeoul.className = `status-pill ${hasSeoul ? 'status-on' : 'status-off'}`;
      }
      if (badgeMadangs) {
        badgeMadangs.textContent = hasMadangs ? `등록됨 (${data.madangs_api_key_masked || '****'})` : '미등록';
        badgeMadangs.className = `status-pill ${hasMadangs ? 'status-on' : 'status-off'}`;
      }
      if (inputMadangsRegions) {
        inputMadangsRegions.value = data.madangs_regions || '';
      }
      if (inputMadangsMax && data.madangs_max_items) {
        inputMadangsMax.value = data.madangs_max_items;
      }

      if (data.rate_limit_seconds) {
        el.inputRateLimit.value = data.rate_limit_seconds;
      }
      if (data.open_law_mcp_url) {
        state.openLawMcpUrl = data.open_law_mcp_url;
        el.txtOpenLawUrl.textContent = data.open_law_mcp_url;
        el.linkOpenLawMcp.href = data.open_law_mcp_url;
      }
      if (data.dropbox_dir) {
        el.txtDropboxDir.textContent = data.dropbox_dir;
      }
    } catch (err) {
      showToast(`설정 조회 실패: ${err.message}`, 'error');
    }
  }

  function closeSettingsModal() {
    el.settingsModal.classList.add('hidden');
  }

  async function handleSaveSettings(event) {
    event.preventDefault();
    el.btnSaveSettings.disabled = true;

    const payload = {
      rate_limit_seconds: Number(el.inputRateLimit.value || 15),
    };
    if (el.inputGeminiKey.value.trim()) {
      payload.gemini_api_key = el.inputGeminiKey.value.trim();
    }
    if (el.inputOnbidKey.value.trim()) {
      payload.onbid_api_key = el.inputOnbidKey.value.trim();
      payload.data_go_kr_key = el.inputOnbidKey.value.trim();
    }
    const inputVworld = document.getElementById('inputVworldKey');
    const inputKakaoMapKey = document.getElementById('inputKakaoMapKey');
    const inputSeoul = document.getElementById('inputSeoulKey');
    const inputMadangs = document.getElementById('inputMadangsKey');
    const inputMadangsRegions = document.getElementById('inputMadangsRegions');
    const inputMadangsMax = document.getElementById('inputMadangsMaxItems');
    if (inputVworld && inputVworld.value.trim()) {
      payload.vworld_api_key = inputVworld.value.trim();
    }
    if (inputKakaoMapKey && inputKakaoMapKey.value.trim()) {
      payload.kakao_map_js_key = inputKakaoMapKey.value.trim();
    }
    if (inputSeoul && inputSeoul.value.trim()) {
      payload.seoul_api_key = inputSeoul.value.trim();
    }
    if (inputMadangs && inputMadangs.value.trim()) {
      payload.madangs_api_key = inputMadangs.value.trim();
    }
    if (inputMadangsRegions) {
      payload.madangs_regions = inputMadangsRegions.value.trim();
    }
    if (inputMadangsMax) {
      payload.madangs_max_items = Number(inputMadangsMax.value || 50);
    }

    try {
      await apiFetch('/api/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      try {
        const mcfg = await apiFetch('/api/map/config');
        state.vworldKey = (mcfg && mcfg.vworld_key) || '';
        state.kakaoMapKey = (mcfg && (mcfg.kakao_map_js_key || mcfg.kakao_map_key)) || '';
        window.__VWORLD_KEY = state.vworldKey;
        window.__KAKAO_MAP_KEY = state.kakaoMapKey;
        if (window.RedevMapV2) {
          window.RedevMapV2.updateData({
            vworldKey: state.vworldKey,
            kakaoMapKey: state.kakaoMapKey,
          });
        }
      } catch {
        // Ignore map config refresh errors
      }
      showToast('API 및 엔진 설정이 저장되었습니다.', 'success');
      closeSettingsModal();
    } catch (err) {
      showToast(`설정 저장 실패: ${err.message}`, 'error');
    } finally {
      el.btnSaveSettings.disabled = false;
    }
  }

  /* ------------------------------------------------------------------------
     Filter Helpers & Reset
     ------------------------------------------------------------------------ */

  function syncToggleABButton() {
    const isAB = state.grades === 'A,B';
    el.btnToggleAB.classList.toggle('active', isAB);
    el.btnToggleAB.setAttribute('aria-pressed', String(isAB));
  }

  function syncRightChipsUI() {
    el.rightFilterGroup.querySelectorAll('button[data-right]').forEach((b) => {
      b.classList.toggle('active', b.dataset.right === state.specialRight);
    });
    el.activeRightIndicator.classList.toggle('hidden', !state.specialRight);
  }

  function resetAllFilters() {
    state.nlQuery = '';
    state.parsedQuery = null;
    state.grades = '';
    state.specialRight = '';
    state.shareFilter = 'all';
    state.farmlandCert = '';
    state.roadStatus = '';
    state.propertyType = '';
    state.minPrice = '';
    state.maxPrice = '';
    state.minAppraisal = '';
    state.maxAppraisal = '';
    state.minLandPy = '';
    state.maxLandPy = '';
    state.minBldgPy = '';
    state.maxBldgPy = '';
    state.usageGroup = '';
    state.failFilter = '';
    state.requireRoadAccess = false;
    state.region = '';
    state.sigungu = '';
    state.emd = '';
    state.excludeRights = [];
    state.includeZones = [];
    state.excludeZones = [];
    state.topoHeight = '';
    state.topoShape = '';
    state.maxSlopeDeg = '';
    state.permitBlueprint = null;
    state.lawAliasesResolved = [];
    state.permitStats = null;
    state.permitCardCollapsed = false;
    state.statusMode = '진행중';
    state.source = '';
    state.sortBy = 'grade_price';
    state.saleDate = '';
    state.courtName = '';
    state.mapStatusFilter = '';
    state.mapSelectedId = null;
    state.lastRelaxed = false;
    state.lastRelaxedNote = '';
    if (window.PrecisionFilterUI && typeof window.PrecisionFilterUI.resetSilent === 'function') {
      window.PrecisionFilterUI.resetSilent();
    }

    el.nlSearchInput.value = '';
    el.mapSearchInput.value = '';
    el.shareFilterSelect.value = 'all';
    el.farmlandCertSelect.value = '';
    if (el.roadStatusSelect) el.roadStatusSelect.value = '';
    el.gradeSelect.value = '';
    el.propertyTypeSelect.value = '';
    el.maxPriceSelect.value = '';
    el.regionSelect.value = '';
    el.sourceSelect.value = '';
    el.sortSelect.value = 'grade_price';

    syncToggleABButton();
    syncRightChipsUI();
    syncMapQuickFilterPills();
    updateMapFilterBadge();
    renderMapPreviewCard(null);
    renderParsedChipsBar();
    renderPermitAdvisorCard(null);
    renderRelaxedSearchBanner();
    loadProperties();
  }

  /* ------------------------------------------------------------------------
     Feature D: Madang-Style 재개발·재건축 Theme Tab
     ------------------------------------------------------------------------ */

  function getRedevZoneCount(z) {
    if (!z || typeof z !== 'object') return 0;
    return Number(z.item_count ?? z.count ?? 0);
  }

  function addKoreanBaseTileLayer(map, options = {}) {
    if (!window.L || !map) return { baseLayer: null, satLayer: null };
    const vk = state.vworldKey || '';
    let baseLayer = null;
    let satLayer = null;
    if (vk) {
      baseLayer = window.L.tileLayer(`https://api.vworld.kr/req/wmts/1.0.0/${vk}/Base/{z}/{y}/{x}.png`, {
        maxZoom: 19,
        minZoom: 6,
        attribution: '&copy; 국토교통부 VWorld',
      }).addTo(map);
      satLayer = window.L.layerGroup([
        window.L.tileLayer(`https://api.vworld.kr/req/wmts/1.0.0/${vk}/Satellite/{z}/{y}/{x}.jpeg`, {
          maxZoom: 19,
          minZoom: 6,
          attribution: '&copy; 국토교통부 VWorld 위성',
        }),
        window.L.tileLayer(`https://api.vworld.kr/req/wmts/1.0.0/${vk}/Hybrid/{z}/{y}/{x}.png`, {
          maxZoom: 19,
          minZoom: 6,
        }),
      ]);
    } else {
      baseLayer = window.L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
        maxZoom: 19,
        attribution: '&copy; OpenStreetMap',
      }).addTo(map);
    }
    return { baseLayer, satLayer };
  }

  function initRedevMapEngine() {
    if (!el.redevMapCanvas || !window.RedevMapV2) return;
    window.RedevMapV2.init({
      container: el.redevMapCanvas,
      vworldKey: state.vworldKey || '',
      kakaoMapKey: state.kakaoMapKey || '',
      onSelectProperty: (propId) => selectProperty(propId),
      onSelectZone: (zoneId) => selectRedevZone(zoneId),
      onFilterByPolygon: (polyProps) => filterRedevTableByPolygon(polyProps),
      toast: showToast,
    });
  }

  function filterRedevTableByPolygon(polyProps) {
    if (!polyProps || !el.redevPropertyTableBody) return;
    const ids = Array.isArray(polyProps.property_ids) ? polyProps.property_ids : [];
    const pool = [...(state.redev.items || [])];
    const seen = new Set(pool.map((x) => x.id));
    for (const it of state.properties || []) {
      if (!seen.has(it.id)) pool.push(it);
    }
    const matched = ids.length ? pool.filter((it) => ids.includes(it.id)) : [];
    if (el.redevTotalCount) {
      el.redevTotalCount.textContent = matched.length.toLocaleString('ko-KR');
    }
    if (el.redevSelectedZoneChip && el.redevSelectedZoneText) {
      el.redevSelectedZoneText.textContent = `${polyProps.name || '정비구역'} (${polyProps.category || '정비구역'})`;
      el.redevSelectedZoneChip.classList.remove('hidden');
    }
    if (!matched.length) {
      el.redevPropertyTableBody.innerHTML = `<tr><td colspan="6" class="table-empty">'${escapeHtml(polyProps.name || '정비구역')}' 구역에 현재 진행 중인 경공매 물건이 없습니다.</td></tr>`;
      return;
    }
    el.redevPropertyTableBody.innerHTML = matched.map(renderPropertyRowHtml).join('');
  }

  function renderRedevZoneList() {
    if (!el.redevZoneList) return;
    const allZones = state.redev.zones || [];
    const q = String(state.redev.zoneSearch || '').trim().toLowerCase();
    const zones = q
      ? allZones.filter((z) => {
          const hay = `${z.name || ''} ${z.district || ''} ${z.region || ''} ${z.project_type || ''}`.toLowerCase();
          return hay.includes(q);
        })
      : allZones;

    if (el.redevZoneCountBadge) {
      el.redevZoneCountBadge.textContent = `${zones.length.toLocaleString('ko-KR')}개 구역`;
    }

    if (!zones.length) {
      el.redevZoneList.innerHTML = '<div class="redev-zone-empty">조건에 해당하는 정비구역이 없습니다.</div>';
      return;
    }

    el.redevZoneList.innerHTML = zones.map((z, idx) => {
      const count = getRedevZoneCount(z);
      const isAct = Boolean(state.redev.selectedZoneId && state.redev.selectedZoneId === z.id);
      const subParts = [z.district || z.region, z.project_type, z.stage].filter(Boolean);

      return `
        <button
          type="button"
          class="redev-zone-item ${isAct ? 'active' : ''}"
          data-redev-zone-id="${escapeHtml(z.id)}"
          role="option"
          aria-selected="${isAct}"
          title="${escapeHtml(z.summary || z.name || '')}"
        >
          <span class="redev-zone-rank">${idx + 1}</span>
          <span class="redev-zone-info">
            <span class="redev-zone-name">${escapeHtml(z.name || '정비구역')}</span>
            <span class="redev-zone-sub">${escapeHtml(subParts.join(' · '))}</span>
          </span>
          <span class="redev-zone-count ${count === 0 ? 'zero' : ''}">${count}건</span>
        </button>
      `;
    }).join('');
  }

  function renderRedevMap() {
    if (!el.redevMapCanvas || !window.RedevMapV2) return;
    window.RedevMapV2.updateData({
      zones: state.redev.zones || [],
      items: state.redev.items || [],
      allProperties: state.properties || [],
      selectedZoneId: state.redev.selectedZoneId || '',
      source: state.redev.source || '',
      onlyWithItems: Boolean(state.redev.onlyWithItems),
      showNames: Boolean(state.redev.showNames),
      vworldKey: state.vworldKey || '',
      kakaoMapKey: state.kakaoMapKey || '',
    });
  }

  function renderRedevPropertyTable() {
    if (!el.redevPropertyTableBody) return;
    const allItems = state.redev.items || [];
    const selectedId = state.redev.selectedZoneId;
    const selectedZone = selectedId
      ? (state.redev.zones || []).find((z) => z.id === selectedId)
      : null;

    const filtered = selectedId
      ? allItems.filter((item) => item.redev_zone_id === selectedId || (selectedZone && item.redev_zone_name === selectedZone.name))
      : allItems;

    if (el.redevTotalCount) {
      el.redevTotalCount.textContent = filtered.length.toLocaleString('ko-KR');
    }

    if (el.redevSelectedZoneChip && el.redevSelectedZoneText) {
      if (selectedZone) {
        el.redevSelectedZoneText.textContent = `${selectedZone.name} (${selectedZone.project_type || '정비구역'} · ${selectedZone.stage || ''})`;
        el.redevSelectedZoneChip.classList.remove('hidden');
      } else {
        el.redevSelectedZoneChip.classList.add('hidden');
      }
    }

    if (!filtered.length) {
      el.redevPropertyTableBody.innerHTML = `
        <tr><td colspan="6" class="table-empty">${selectedZone
          ? `'${escapeHtml(selectedZone.name)}' 구역에 현재 진행 중인 경공매 물건이 없습니다.`
          : '선택한 조건에 해당하는 재개발·재건축 경공매 물건이 없습니다.'}</td></tr>
      `;
      return;
    }

    el.redevPropertyTableBody.innerHTML = filtered.map(renderPropertyRowHtml).join('');
  }

  function selectRedevZone(zoneId) {
    const nextId = (zoneId && state.redev.selectedZoneId === zoneId) ? '' : (zoneId || '');
    state.redev.selectedZoneId = nextId;
    renderRedevZoneList();
    renderRedevPropertyTable();

    if (window.RedevMapV2) {
      if (nextId) {
        const z = (state.redev.zones || []).find((item) => item.id === nextId);
        if (z && Number(z.lat) > 32 && Number(z.lng) > 124) {
          renderRedevMap();
          window.RedevMapV2.focusZone(z.lat, z.lng, z.id);
          return;
        }
      }
      renderRedevMap();
    }
  }

  async function loadRedevZones() {
    const params = new URLSearchParams();
    if (state.redev.source) params.set('source', state.redev.source);
    if (state.redev.region) params.set('region', state.redev.region);
    if (state.redev.projectType) params.set('project_type', state.redev.projectType);
    if (state.redev.stage) params.set('stage', state.redev.stage);
    params.set('only_with_items', state.redev.onlyWithItems ? 'true' : 'false');

    try {
      const data = await apiFetch(`/api/redev/zones?${params.toString()}`);
      state.redev.zones = Array.isArray(data && data.zones) ? data.zones : [];
      state.redev.districts = Array.isArray(data && data.districts) ? data.districts : [];
      state.redev.items = Array.isArray(data && data.items) ? data.items : [];
      state.redev.totalItems = Number((data && data.total_items) ?? state.redev.items.length);

      if (state.redev.selectedZoneId && !state.redev.zones.some((z) => z.id === state.redev.selectedZoneId)) {
        state.redev.selectedZoneId = '';
      }

      renderRedevZoneList();
      renderRedevMap();
      renderRedevPropertyTable();
    } catch (err) {
      if (el.redevZoneList) {
        el.redevZoneList.innerHTML = `<div class="redev-zone-empty">재개발·재건축 조회 오류: ${escapeHtml(err.message)}</div>`;
      }
      if (el.redevPropertyTableBody) {
        el.redevPropertyTableBody.innerHTML = `<tr><td colspan="6" class="table-empty">재개발·재건축 목록 조회 오류: ${escapeHtml(err.message)}</td></tr>`;
      }
      showToast(`재개발·재건축 조회 실패: ${err.message}`, 'error');
    }
  }

  /* ------------------------------------------------------------------------
     Event Bindings
     ------------------------------------------------------------------------ */

  function bindEvents() {
    // Brand Home Link
    el.brandHomeLink.addEventListener('click', (e) => {
      e.preventDefault();
      switchTab('search', { skipLoad: true });
      resetAllFilters();
    });

    // Portal Nav Tabs
    el.navTabs.forEach((tab) => {
      tab.addEventListener('click', () => {
        switchTab(tab.dataset.tab);
      });
    });

    // Sync current PrecisionFilterUI state into app state without dropping active sidebar chips!
    function syncStateFromPrecisionSidebar(f) {
      if (!f || typeof f !== 'object') return;
      state.region = f.region || '';
      state.sigungu = f.sigungu || '';
      state.emd = f.emd || '';
      state.courtName = f.courtName || '';
      state.propertyType = Array.isArray(f.propertyTypes) ? f.propertyTypes.join(',') : (f.propertyType || '');
      state.failFilter = f.failFilter || '';
      state.statusMode = f.statusMode || '진행중';
      state.specialRight = Array.isArray(f.specialRightsInclude) ? f.specialRightsInclude.join(',') : '';
      state.excludeRights = Array.isArray(f.excludeRights) ? f.excludeRights.slice() : [];
      state.includeZones = Array.isArray(f.includeZones) ? f.includeZones.slice() : [];
      state.excludeZones = Array.isArray(f.excludeZones) ? f.excludeZones.slice() : [];
      state.topoHeight = f.topoHeight || '';
      state.topoShape = f.topoShape || '';
      state.maxSlopeDeg = f.maxSlopeDeg || '';
      state.minAppraisal = f.minAppraisal || '';
      state.maxAppraisal = f.maxAppraisal || '';
      state.minPrice = f.minPrice || '';
      state.maxPrice = f.maxPrice || '';
      state.minLandPy = f.minLandPy || '';
      state.maxLandPy = f.maxLandPy || '';
      state.minBldgPy = f.minBldgPy || '';
      state.maxBldgPy = f.maxBldgPy || '';
      if (f.shareFilter !== undefined) {
        state.shareFilter = f.shareFilter || 'all';
        if (el.shareFilterSelect) el.shareFilterSelect.value = state.shareFilter;
      }
      if (f.roadStatus !== undefined) {
        state.roadStatus = f.roadStatus || '';
        if (el.roadStatusSelect) el.roadStatusSelect.value = state.roadStatus;
      }
      if (f.source !== undefined) {
        state.source = f.source || '';
        if (el.sourceSelect) el.sourceSelect.value = state.source;
      }
      if (f.grades !== undefined) {
        state.grades = f.grades || '';
        if (el.gradeSelect) el.gradeSelect.value = state.grades;
      }
      if (el.regionSelect) el.regionSelect.value = state.region;
      if (el.propertyTypeSelect) el.propertyTypeSelect.value = state.propertyType;
    }

    // Natural-Language / Combined Search Submit (preserves active left-sidebar filters!)
    el.nlSearchForm.addEventListener('submit', (e) => {
      e.preventDefault();
      const q = el.nlSearchInput.value.trim();
      state.safetyModeOverride = '';
      state.currentPage = 1;

      if (window.PrecisionFilterUI && typeof window.PrecisionFilterUI.getSnapshot === 'function') {
        // If user explicitly typed a different 시·도 in the search box (e.g. '인천 금곡' while '경남' was selected), clear conflicting sidebar region!
        if (q) {
          const snapPre = window.PrecisionFilterUI.getSnapshot();
          const mSido = q.match(/(?:^|\s)(서울|경기|인천|부산|대구|대전|광주|울산|세종|강원|충북|충남|전북|전남|경북|경남|제주|수도권)/);
          if (mSido && snapPre && snapPre.region && mSido[1] !== snapPre.region) {
            if (typeof window.PrecisionFilterUI.clearRegionSilent === 'function') {
              window.PrecisionFilterUI.clearRegionSilent();
            }
          }
        }
        syncStateFromPrecisionSidebar(window.PrecisionFilterUI.getSnapshot());
      }
      syncToggleABButton();
      syncRightChipsUI();
      syncMisgoSidebarControls();
      state.nlQuery = q;
      if (state.activeTab === 'calendar') {
        switchTab('search', { skipLoad: true });
      }
      loadProperties();
    });

    // Reset button
    el.btnNlReset.addEventListener('click', resetAllFilters);

    // 5 Quick Example Chips
    el.exampleChips.forEach((chip) => {
      chip.addEventListener('click', () => {
        const q = chip.dataset.query || '';
        // Clear manual & sidebar filters that might conflict with the example query
        if (window.PrecisionFilterUI && typeof window.PrecisionFilterUI.resetSilent === 'function') {
          window.PrecisionFilterUI.resetSilent();
        }
        state.grades = '';
        el.gradeSelect.value = '';
        syncToggleABButton();
        state.shareFilter = 'all';
        el.shareFilterSelect.value = 'all';
        state.farmlandCert = '';
        el.farmlandCertSelect.value = '';
        state.roadStatus = '';
        if (el.roadStatusSelect) el.roadStatusSelect.value = '';
        state.propertyType = '';
        el.propertyTypeSelect.value = '';
        state.maxPrice = '';
        state.minPrice = '';
        el.maxPriceSelect.value = '';
        state.region = '';
        state.sigungu = '';
        state.emd = '';
        state.excludeRights = [];
        state.includeZones = [];
        state.excludeZones = [];
        state.topoHeight = '';
        state.topoShape = '';
        state.maxSlopeDeg = '';
        state.minAppraisal = '';
        state.maxAppraisal = '';
        state.minLandPy = '';
        state.maxLandPy = '';
        state.minBldgPy = '';
        state.maxBldgPy = '';
        el.regionSelect.value = '';
        state.source = '';
        el.sourceSelect.value = '';
        state.specialRight = '';
        syncRightChipsUI();
        state.saleDate = '';
        state.courtName = '';
        state.currentPage = 1;

        state.nlQuery = q;
        el.nlSearchInput.value = q;
        if (state.activeTab !== 'search') {
          switchTab('search', { skipLoad: true });
        }
        loadProperties();
      });
    });

    // Removable chips inside #parsedChipsBar (calendar sale_date / court_name)
    el.parsedChipsBar.addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-remove]');
      if (!btn) return;
      const key = btn.dataset.remove;
      if (key === 'saleDate') state.saleDate = '';
      if (key === 'courtName') state.courtName = '';
      loadProperties();
    });

    // Real-estate only toggle (default ON)
    if (el.chkOnlyRealEstate) {
      el.chkOnlyRealEstate.addEventListener('change', () => {
        state.onlyRealEstate = Boolean(el.chkOnlyRealEstate.checked);
        loadProperties();
      });
    }

    // Active (non-expired) only toggle (default ON)
    if (el.chkOnlyActive) {
      el.chkOnlyActive.addEventListener('change', () => {
        state.onlyActive = Boolean(el.chkOnlyActive.checked);
        loadProperties();
      });
    }
    if (el.btnJumpClosedTab) {
      el.btnJumpClosedTab.addEventListener('click', () => switchTab('closed'));
    }
    if (el.btnBackToActiveFromClosed) {
      el.btnBackToActiveFromClosed.addEventListener('click', () => switchTab('search'));
    }
    if (el.btnSyncOnbidClosed) {
      el.btnSyncOnbidClosed.addEventListener('click', async () => {
        const origText = el.btnSyncOnbidClosed.textContent;
        el.btnSyncOnbidClosed.disabled = true;
        el.btnSyncOnbidClosed.textContent = '🔄 온비드 개찰결과 대조 중...';
        try {
          const res = await apiFetch('/api/sync/onbid-closed?days=14&include_cancelled=false', { method: 'POST' });
          showToast(res.message || '온비드 낙찰·취소 물건 정리 완료', 'success');
          await Promise.all([loadStats(), loadProperties()]);
        } catch (err) {
          showToast(`온비드 낙찰 정리 실패: ${err.message}`, 'error');
        } finally {
          el.btnSyncOnbidClosed.disabled = false;
          el.btnSyncOnbidClosed.textContent = origText;
        }
      });
    }

    // 1-click [공략 A~B만 보기] Toggle
    el.btnToggleAB.addEventListener('click', () => {
      state.grades = state.grades === 'A,B' ? '' : 'A,B';
      el.gradeSelect.value = state.grades;
      syncToggleABButton();
      loadProperties();
    });

    // Expandable 12 Special Rights Strip Toggle
    el.btnToggleRightsBar.addEventListener('click', () => {
      const isHidden = el.rightsDrawerBar.classList.toggle('hidden');
      el.btnToggleRightsBar.setAttribute('aria-expanded', String(!isHidden));
    });

    // 12 Special Rights Chips
    el.rightFilterGroup.addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-right]');
      if (!btn) return;
      state.specialRight = btn.dataset.right || '';
      syncRightChipsUI();
      loadProperties();
    });

    // Compact Filter Selects
    el.shareFilterSelect.addEventListener('change', () => {
      state.shareFilter = el.shareFilterSelect.value;
      loadProperties();
    });

    el.farmlandCertSelect.addEventListener('change', () => {
      state.farmlandCert = el.farmlandCertSelect.value;
      loadProperties();
    });

    if (el.roadStatusSelect) {
      el.roadStatusSelect.addEventListener('change', () => {
        state.roadStatus = el.roadStatusSelect.value;
        loadProperties();
      });
    }

    el.gradeSelect.addEventListener('change', () => {
      state.grades = el.gradeSelect.value;
      syncToggleABButton();
      loadProperties();
    });

    el.propertyTypeSelect.addEventListener('change', () => {
      state.propertyType = el.propertyTypeSelect.value;
      loadProperties();
    });

    el.maxPriceSelect.addEventListener('change', () => {
      state.maxPrice = el.maxPriceSelect.value;
      loadProperties();
    });

    el.regionSelect.addEventListener('change', () => {
      state.region = el.regionSelect.value;
      loadProperties();
    });

    el.sourceSelect.addEventListener('change', () => {
      state.source = el.sourceSelect.value;
      loadProperties();
    });

    el.sortSelect.addEventListener('change', () => {
      state.sortBy = el.sortSelect.value;
      loadProperties();
    });

    // Table Row Click, Thumbnail Lightbox Click & Heart Button Click
    el.propertyTableBody.addEventListener('click', (e) => {
      const heartBtn = e.target.closest('button[data-fav-id]');
      if (heartBtn) {
        e.stopPropagation();
        toggleFavoriteProperty(Number(heartBtn.dataset.favId));
        return;
      }

      const lightboxTrigger = e.target.closest('[data-lightbox-id]');
      if (lightboxTrigger) {
        e.stopPropagation();
        openPhotoLightbox(Number(lightboxTrigger.dataset.lightboxId), 0);
        return;
      }

      const row = e.target.closest('tr[data-id]');
      if (row) {
        selectProperty(Number(row.dataset.id));
      }
    });

    el.propertyTableBody.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter' && e.key !== ' ') return;
      const row = e.target.closest('tr[data-id]');
      if (!row || e.target.closest('button')) return;
      e.preventDefault();
      selectProperty(Number(row.dataset.id));
    });

    // Detail Page Back Button
    el.btnBackFromDetail.addEventListener('click', () => closeDetailPage());

    // Map Search & Quick Filter Controls
    el.mapSearchForm.addEventListener('submit', (e) => {
      e.preventDefault();
      state.nlQuery = el.mapSearchInput.value.trim();
      el.nlSearchInput.value = state.nlQuery;
      loadProperties().then(() => fitMapToProperties());
    });

    el.btnMapReset.addEventListener('click', () => {
      resetAllFilters();
    });

    el.mapQuickFilters.addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-map-filter]');
      if (!btn) return;
      const key = btn.dataset.mapFilter;
      if (key === 'active') {
        state.mapStatusFilter = state.mapStatusFilter === '진행중' ? '' : '진행중';
      } else if (key === 'new') {
        state.mapStatusFilter = state.mapStatusFilter === '신건' ? '' : '신건';
      } else if (key === 'onbid') {
        state.source = state.source === '온비드공매' ? '' : '온비드공매';
        el.sourceSelect.value = state.source;
      } else if (key === 'exclude_share') {
        state.shareFilter = state.shareFilter === 'exclude_share' ? 'all' : 'exclude_share';
        el.shareFilterSelect.value = state.shareFilter;
      } else if (key === 'no_farmland_cert') {
        state.farmlandCert = state.farmlandCert === 'false' ? '' : 'false';
        el.farmlandCertSelect.value = state.farmlandCert;
      } else if (key === 'grade_ab') {
        state.grades = state.grades === 'A,B' ? '' : 'A,B';
        el.gradeSelect.value = state.grades;
        syncToggleABButton();
      }
      syncMapQuickFilterPills();
      loadProperties();
    });

    el.btnToggleCluster.addEventListener('click', () => {
      const nextCluster = !shouldShowClusters();
      state.forceClusterMode = nextCluster;
      updateClusterToggleUI();
      renderMapPins();
    });

    el.btnMapFitBounds.addEventListener('click', fitMapToProperties);
    el.btnMapToList.addEventListener('click', () => switchTab('search'));
    el.mapRegionBtns.forEach((btn) => {
      btn.addEventListener('click', () => jumpMapToRegion(btn.dataset.regionJump));
    });

    // Left Slide-in Map Filter Drawer Controls
    el.btnOpenMapFilter.addEventListener('click', openMapFilterDrawer);
    el.btnCloseMapFilter.addEventListener('click', closeMapFilterDrawer);

    el.mfUsageGroup.addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-usage]');
      if (!btn) return;
      el.mfUsageGroup.querySelectorAll('button[data-usage]').forEach((b) => b.classList.toggle('active', b === btn));
    });

    el.mfFailGroup.addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-fail]');
      if (!btn) return;
      el.mfFailGroup.querySelectorAll('button[data-fail]').forEach((b) => b.classList.toggle('active', b === btn));
    });

    const bindRangePair = (minIn, maxIn, minSl, maxSl, cap) => {
      minSl.addEventListener('input', () => {
        if (Number(minSl.value) > Number(maxSl.value)) maxSl.value = minSl.value;
        minIn.value = Number(minSl.value) > 0 ? minSl.value : '';
        maxIn.value = Number(maxSl.value) < cap ? maxSl.value : '';
        updateDrawerRangeLabels();
      });
      maxSl.addEventListener('input', () => {
        if (Number(maxSl.value) < Number(minSl.value)) minSl.value = maxSl.value;
        minIn.value = Number(minSl.value) > 0 ? minSl.value : '';
        maxIn.value = Number(maxSl.value) < cap ? maxSl.value : '';
        updateDrawerRangeLabels();
      });
      minIn.addEventListener('input', () => {
        minSl.value = Math.max(0, Math.min(cap, Number(minIn.value || 0)));
        updateDrawerRangeLabels();
      });
      maxIn.addEventListener('input', () => {
        maxSl.value = maxIn.value === '' ? cap : Math.max(0, Math.min(cap, Number(maxIn.value)));
        updateDrawerRangeLabels();
      });
    };

    bindRangePair(el.mfMinPriceInput, el.mfMaxPriceInput, el.mfMinPriceSlider, el.mfMaxPriceSlider, 150000);
    bindRangePair(el.mfMinAppraisalInput, el.mfMaxAppraisalInput, el.mfMinAppraisalSlider, el.mfMaxAppraisalSlider, 150000);
    bindRangePair(el.mfMinLandInput, el.mfMaxLandInput, el.mfMinLandSlider, el.mfMaxLandSlider, 225);
    bindRangePair(el.mfMinBldgInput, el.mfMaxBldgInput, el.mfMinBldgSlider, el.mfMaxBldgSlider, 225);

    el.btnSaveMapPreset.addEventListener('click', () => {
      const draft = readDrawerDraftFilters();
      const presets = getSavedMapPresets();
      const name = buildPresetAutoName(draft);
      presets.unshift({ name, filters: draft });
      saveSavedMapPresets(presets.slice(0, 8));
      renderSavedMapPresets();
      showToast(`'${name}' 필터가 저장되었습니다.`, 'success');
    });

    el.mapSavedPresets.addEventListener('click', (e) => {
      const delBtn = e.target.closest('button[data-preset-del]');
      if (delBtn) {
        const idx = Number(delBtn.dataset.presetDel);
        const presets = getSavedMapPresets();
        presets.splice(idx, 1);
        saveSavedMapPresets(presets);
        renderSavedMapPresets();
        showToast('저장된 필터가 삭제되었습니다.', 'info');
        return;
      }
      const applyBtn = e.target.closest('button[data-preset-idx]');
      if (applyBtn) {
        const idx = Number(applyBtn.dataset.presetIdx);
        const presets = getSavedMapPresets();
        const target = presets[idx];
        if (!target || !target.filters) return;
        applyFiltersObjectToState(target.filters);
        syncMapFilterDrawerFromState();
        loadProperties().then(() => fitMapToProperties());
        showToast(`'${target.name}' 필터를 적용했습니다.`, 'success');
      }
    });

    el.btnMfReset.addEventListener('click', resetMapFilterDrawerUI);

    el.btnMfClear.addEventListener('click', () => {
      resetMapFilterDrawerUI();
      applyFiltersObjectToState(readDrawerDraftFilters());
      closeMapFilterDrawer();
      loadProperties().then(() => fitMapToProperties());
      showToast('지도 상세 필터를 모두 제거했습니다.', 'info');
    });

    el.btnMfApply.addEventListener('click', () => {
      applyFiltersObjectToState(readDrawerDraftFilters());
      closeMapFilterDrawer();
      loadProperties().then(() => fitMapToProperties());
    });

    // Feature D: 재개발·재건축 Theme Tab Controls
    if (el.redevSourceGroup) {
      el.redevSourceGroup.addEventListener('click', (e) => {
        const btn = e.target.closest('button[data-redev-source]');
        if (!btn) return;
        state.redev.source = btn.dataset.redevSource || '';
        el.redevSourceGroup.querySelectorAll('button[data-redev-source]').forEach((b) => {
          b.classList.toggle('active', b === btn);
        });
        loadRedevZones();
      });
    }

    if (el.redevProjectTypeSelect) {
      el.redevProjectTypeSelect.addEventListener('change', () => {
        state.redev.projectType = el.redevProjectTypeSelect.value;
        loadRedevZones();
      });
    }

    if (el.redevStageSelect) {
      el.redevStageSelect.addEventListener('change', () => {
        state.redev.stage = el.redevStageSelect.value;
        loadRedevZones();
      });
    }

    if (el.redevRegionSelect) {
      el.redevRegionSelect.value = state.redev.region || '';
      if (el.redevRegionDisplayText) {
        const initOpt = el.redevRegionSelect.options[el.redevRegionSelect.selectedIndex];
        el.redevRegionDisplayText.textContent = initOpt ? initOpt.textContent : '전체 지역';
      }
      el.redevRegionSelect.addEventListener('change', () => {
        state.redev.region = el.redevRegionSelect.value;
        if (el.redevRegionDisplayText) {
          const selOpt = el.redevRegionSelect.options[el.redevRegionSelect.selectedIndex];
          el.redevRegionDisplayText.textContent = selOpt ? selOpt.textContent : '전체 지역';
        }
        loadRedevZones();
      });
    }

    if (el.btnRedevSearchToggle && el.redevZoneSearchWrap) {
      el.btnRedevSearchToggle.addEventListener('click', () => {
        const isHidden = el.redevZoneSearchWrap.classList.toggle('hidden');
        el.btnRedevSearchToggle.classList.toggle('active', !isHidden);
        el.btnRedevSearchToggle.setAttribute('aria-expanded', String(!isHidden));
        if (!isHidden && el.redevZoneSearchInput) {
          el.redevZoneSearchInput.focus();
        } else if (isHidden && el.redevZoneSearchInput) {
          el.redevZoneSearchInput.value = '';
          state.redev.zoneSearch = '';
          renderRedevZoneList();
        }
      });
    }

    if (el.redevZoneSearchInput) {
      el.redevZoneSearchInput.addEventListener('input', () => {
        state.redev.zoneSearch = el.redevZoneSearchInput.value || '';
        renderRedevZoneList();
      });
    }

    if (el.redevOnlyWithItemsChk) {
      el.redevOnlyWithItemsChk.addEventListener('change', () => {
        state.redev.onlyWithItems = Boolean(el.redevOnlyWithItemsChk.checked);
        loadRedevZones();
        renderRedevMap();
      });
    }

    if (el.redevShowNamesChk) {
      el.redevShowNamesChk.addEventListener('change', () => {
        state.redev.showNames = Boolean(el.redevShowNamesChk.checked);
        renderRedevMap();
      });
    }

    if (el.redevZoneList) {
      el.redevZoneList.addEventListener('click', (e) => {
        const itemBtn = e.target.closest('button[data-redev-zone-id]');
        if (!itemBtn) return;
        selectRedevZone(itemBtn.dataset.redevZoneId || '');
      });
    }

    if (el.btnRedevClearZone) {
      el.btnRedevClearZone.addEventListener('click', () => {
        selectRedevZone('');
      });
    }

    if (el.redevPropertyTableBody) {
      el.redevPropertyTableBody.addEventListener('click', (e) => {
        const heartBtn = e.target.closest('button[data-fav-id]');
        if (heartBtn) {
          e.stopPropagation();
          toggleFavoriteProperty(Number(heartBtn.dataset.favId));
          return;
        }
        const lightboxTrigger = e.target.closest('[data-lightbox-id]');
        if (lightboxTrigger) {
          e.stopPropagation();
          openPhotoLightbox(Number(lightboxTrigger.dataset.lightboxId), 0);
          return;
        }
        const row = e.target.closest('tr[data-id]');
        if (row) {
          selectProperty(Number(row.dataset.id));
        }
      });

      el.redevPropertyTableBody.addEventListener('keydown', (e) => {
        if (e.key !== 'Enter' && e.key !== ' ') return;
        const row = e.target.closest('tr[data-id]');
        if (!row || e.target.closest('button')) return;
        e.preventDefault();
        selectProperty(Number(row.dataset.id));
      });
    }

    // Calendar Controls
    el.btnCalPrev.addEventListener('click', () => {
      state.calMonth -= 1;
      if (state.calMonth < 1) {
        state.calMonth = 12;
        state.calYear -= 1;
      }
      loadCalendar();
    });

    el.btnCalNext.addEventListener('click', () => {
      state.calMonth += 1;
      if (state.calMonth > 12) {
        state.calMonth = 1;
        state.calYear += 1;
      }
      loadCalendar();
    });

    el.btnCalToday.addEventListener('click', () => {
      const now = new Date();
      state.calYear = now.getFullYear();
      state.calMonth = now.getMonth() + 1;
      state.calSelectedDate = getLocalTodayStr();
      loadCalendar();
    });

    el.calDaysGrid.addEventListener('click', (e) => {
      const cell = e.target.closest('button[data-date]');
      if (!cell) return;
      state.calSelectedDate = cell.dataset.date;
      renderCalendarGrid();
      renderCalendarBreakdown();
    });

    el.calModePills.forEach((pill) => {
      pill.addEventListener('click', () => {
        state.calMode = pill.dataset.calMode || 'court';
        el.calModePills.forEach((p) => p.classList.toggle('active', p === pill));
        renderCalendarBreakdown();
      });
    });

    el.calBreakdownList.addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-cal-filter-type]');
      if (!btn) return;
      applyCalendarDrilldown(btn.dataset.calFilterType, btn.dataset.calFilterVal || '');
    });

    // Drag & Drop File Upload
    el.dropZone.addEventListener('click', () => el.fileInput.click());
    el.dropZone.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        el.fileInput.click();
      }
    });
    el.fileInput.addEventListener('change', () => {
      if (el.fileInput.files && el.fileInput.files.length) {
        handleUploadFiles(el.fileInput.files);
        el.fileInput.value = '';
      }
    });
    ['dragenter', 'dragover'].forEach((evt) => {
      el.dropZone.addEventListener(evt, (e) => {
        e.preventDefault();
        e.stopPropagation();
        el.dropZone.classList.add('drag-over');
      });
    });
    ['dragleave', 'drop'].forEach((evt) => {
      el.dropZone.addEventListener(evt, (e) => {
        e.preventDefault();
        e.stopPropagation();
        el.dropZone.classList.remove('drag-over');
      });
    });
    el.dropZone.addEventListener('drop', (e) => {
      const files = e.dataTransfer && e.dataTransfer.files;
      if (files && files.length) {
        handleUploadFiles(files);
      }
    });

    // Topbar Actions & Settings Modal
    if (el.btnAutoWatchToggle) {
      el.btnAutoWatchToggle.addEventListener('click', handleToggleAutoWatch);
    }
    if (el.pdfUrlImportForm) {
      el.pdfUrlImportForm.addEventListener('submit', handleFetchPdfUrl);
    }
    el.btnScanDropbox.addEventListener('click', handleScanDropbox);
    el.btnSyncOnbid.addEventListener('click', handleSyncOnbid);
    el.btnOpenSettings.addEventListener('click', openSettingsModal);

    // Court Auction & Bankruptcy 1-Click Bridge Modal
    const btnOpenBridge = document.getElementById('btnOpenBridgeModal');
    const bridgeModal = document.getElementById('bridgeModal');
    const btnCloseBridge = document.getElementById('btnCloseBridge');
    const btnCancelBridge = document.getElementById('btnCancelBridge');
    const bridgePasteForm = document.getElementById('bridgePasteForm');
    const bookmarkletLink = document.getElementById('bookmarkletLink');
    if (bookmarkletLink) {
      const apiOrigin = window.location.origin;
      const bmCode = `javascript:(function(){var t=(document.body&&document.body.innerText)||'';if(t.length<20){alert('전송할 텍스트가 없습니다.');return;}fetch('${apiOrigin}/api/ingest/bookmarklet',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:location.href,title:document.title,text:t.slice(0,15000)})}).then(function(r){return r.json();}).then(function(d){alert(d.message||'내 경매앱에 등록 완료!');}).catch(function(e){alert('전송 실패: 로컬 경매앱(실행하기.bat)이 켜져 있는지 확인하세요.');});})();`;
      bookmarkletLink.setAttribute('href', bmCode);
    }
    const closeBridge = () => { if (bridgeModal) bridgeModal.classList.add('hidden'); };
    const btnRunSync = document.getElementById('btnRunCourtBankruptcySync');
    const btnPauseSync = document.getElementById('btnPauseCourtSync');
    const chkAutoFillAll = document.getElementById('chkCourtAutoFillAll');
    const topSyncPill = document.getElementById('topContinuousSyncPill');
    const topSyncText = document.getElementById('topContinuousSyncText');
    const btnTopPauseSync = document.getElementById('btnTopPauseSync');
    const syncCourtRegionSelect = document.getElementById('syncCourtRegionSelect');
    const syncCourtMaxItems = document.getElementById('syncCourtMaxItems');
    const syncLiveBox = document.getElementById('syncLiveStatusBox');
    const btnTestMadangs = document.getElementById('btnTestMadangs');

    const triggerPauseSync = async () => {
      try {
        await apiFetch('/api/sync/pause', { method: 'POST' });
        showToast('대법원 연속 수집 일시정지를 요청했습니다. 현재 페이지를 마무리한 뒤 중단됩니다.', 'warn');
      } catch (err) {
        showToast(`일시정지 요청 오류: ${err.message}`, 'error');
      }
    };
    if (btnPauseSync) btnPauseSync.addEventListener('click', triggerPauseSync);
    if (btnTopPauseSync) btnTopPauseSync.addEventListener('click', triggerPauseSync);

    if (btnTestMadangs) {
      btnTestMadangs.addEventListener('click', async () => {
        const keyInput = document.getElementById('inputMadangsKey');
        const msgEl = document.getElementById('madangsTestMsg');
        btnTestMadangs.disabled = true;
        btnTestMadangs.textContent = '테스트 중...';
        try {
          const res = await apiFetch('/api/sync/madangs/test', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ api_key: (keyInput && keyInput.value || '').trim() }),
          });
          if (msgEl) {
            msgEl.textContent = res.message || '';
            msgEl.style.color = res.ok ? '#15803d' : '#b91c1c';
          }
          showToast(res.message || '테스트 완료', res.ok ? 'success' : 'warn');
        } catch (err) {
          showToast(`연결 테스트 오류: ${err.message}`, 'error');
        } finally {
          btnTestMadangs.disabled = false;
          btnTestMadangs.textContent = '연결 테스트';
        }
      });
    }

    if (btnRunSync) {
      btnRunSync.addEventListener('click', async () => {
        const courtRegions = (syncCourtRegionSelect && syncCourtRegionSelect.value) || '서울';
        const parsedMax = parseInt((syncCourtMaxItems && syncCourtMaxItems.value) || '200', 10);
        const courtMaxItems = Math.max(5, Math.min(500, Number.isFinite(parsedMax) ? parsedMax : 200));
        const autoFillAll = Boolean(chkAutoFillAll && chkAutoFillAll.checked);

        btnRunSync.disabled = true;
        btnRunSync.textContent = autoFillAll ? '전체 자동 채우기 진행 중...' : '수집 진행 중...';
        if (btnPauseSync) btnPauseSync.classList.remove('hidden');
        if (topSyncPill) topSyncPill.classList.remove('hidden');
        if (topSyncText) topSyncText.textContent = `${courtRegions} 수집 시작...`;
        if (syncLiveBox) {
          syncLiveBox.classList.remove('hidden');
          syncLiveBox.textContent = autoFillAll
            ? `${courtRegions} 전체 끝까지 자동 채우기를 시작합니다 (배치 간 35초 안전 휴식)...`
            : '로컬 0원 대법원 자동 수집(안전 저속 모드) 및 법원 파산공고 수집을 시작합니다...';
        }
        try {
          await apiFetch('/api/sync/court-bankruptcy', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              court_regions: courtRegions,
              court_max_items: courtMaxItems,
              auto_fill_all: autoFillAll,
              batch_rest_sec: 35,
              max_notices: 20,
              use_gemini: true,
            }),
          });
          const poll = setInterval(async () => {
            try {
              const st = await apiFetch('/api/sync/status');
              if (syncLiveBox && st.progress) {
                syncLiveBox.textContent = st.progress;
              }
              if (topSyncText && st.progress) {
                topSyncText.textContent = String(st.progress).slice(0, 56);
              }
              if (!st.running) {
                clearInterval(poll);
                btnRunSync.disabled = false;
                btnRunSync.textContent = '🚀 지금 즉시 대법원+파산 수집 시작';
                if (btnPauseSync) btnPauseSync.classList.add('hidden');
                if (topSyncPill) topSyncPill.classList.add('hidden');
                const lr = st.last_result || {};
                showToast(lr.summary || st.progress || '수집 완료', 'success');
                await Promise.all([loadStats(), loadProperties()]);
              }
            } catch {
              clearInterval(poll);
              btnRunSync.disabled = false;
              btnRunSync.textContent = '🚀 지금 즉시 대법원+파산 수집 시작';
              if (btnPauseSync) btnPauseSync.classList.add('hidden');
              if (topSyncPill) topSyncPill.classList.add('hidden');
            }
          }, 1500);
        } catch (err) {
          showToast(`수집 시작 실패: ${err.message}`, 'error');
          btnRunSync.disabled = false;
          btnRunSync.textContent = '🚀 지금 즉시 대법원+파산 수집 시작';
        }
      });
    }

    if (btnOpenBridge && bridgeModal) {
      btnOpenBridge.addEventListener('click', () => {
        bridgeModal.classList.remove('hidden');
      });
      if (btnCloseBridge) btnCloseBridge.addEventListener('click', closeBridge);
      if (btnCancelBridge) btnCancelBridge.addEventListener('click', closeBridge);
      bridgeModal.addEventListener('click', (e) => { if (e.target === bridgeModal) closeBridge(); });
    }
    if (bridgePasteForm) {
      bridgePasteForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const titleEl = document.getElementById('bridgePasteTitle');
        const textEl = document.getElementById('bridgePasteText');
        const submitBtn = document.getElementById('btnSubmitBridge');
        const rawText = (textEl && textEl.value || '').trim();
        if (rawText.length < 15) {
          showToast('사건/공고 내용을 15자 이상 붙여넣어 주세요.', 'warn');
          return;
        }
        if (submitBtn) submitBtn.disabled = true;
        try {
          const res = await apiFetch('/api/ingest/bookmarklet', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              url: 'manual-paste',
              title: (titleEl && titleEl.value || '').trim() || '대법원/파산 공고',
              text: rawText,
            }),
          });
          showToast(res.message || '자동 분석 및 등록 완료!', 'success');
          if (titleEl) titleEl.value = '';
          if (textEl) textEl.value = '';
          closeBridge();
          await Promise.all([loadStats(), loadProperties()]);
        } catch (err) {
          showToast(`등록 실패: ${err.message}`, 'error');
        } finally {
          if (submitBtn) submitBtn.disabled = false;
        }
      });
    }
    const mainRegionChips = document.getElementById('mainRegionChips');
    if (mainRegionChips) {
      mainRegionChips.addEventListener('click', (e) => {
        const btn = e.target.closest('button[data-quick-region]');
        if (!btn) return;
        const reg = btn.dataset.quickRegion || '';
        state.region = reg;
        if (el.regionSelect) el.regionSelect.value = reg;
        mainRegionChips.querySelectorAll('button[data-quick-region]').forEach((b) => {
          b.classList.toggle('active', (b.dataset.quickRegion || '') === reg);
        });
        loadProperties();
      });
    }

    const MAIN_SAVED_KEY = 'auction_main_saved_filters_v1';
    const renderMainSavedFilters = () => {
      const box = document.getElementById('mainSavedFilterChips');
      if (!box) return;
      let list = [];
      try { list = JSON.parse(localStorage.getItem(MAIN_SAVED_KEY) || '[]'); } catch { list = []; }
      box.innerHTML = list.map((f, idx) => `
        <span style="display:inline-flex;align-items:center;gap:3px;background:#eff6ff;border:1px solid #bfdbfe;border-radius:999px;padding:2px 8px;font-size:11.5px;color:#1d4ed8;">
          <button type="button" data-apply-main-filter="${idx}" style="background:none;border:none;color:inherit;font-weight:700;cursor:pointer;padding:0;">${escapeHtml(f.name)}</button>
          <button type="button" data-del-main-filter="${idx}" style="background:none;border:none;color:#64748b;cursor:pointer;padding:0 2px;">×</button>
        </span>
      `).join('');
    };
    renderMainSavedFilters();
    const btnSaveMainFilter = document.getElementById('btnSaveMainFilter');
    if (btnSaveMainFilter) {
      btnSaveMainFilter.addEventListener('click', () => {
        const label = state.nlQuery || [state.region || '전국', state.propertyType || '전체', state.maxPrice ? `${Math.round(Number(state.maxPrice) / 100000000)}억↓` : ''].filter(Boolean).join(' · ');
        const name = window.prompt('저장할 나만의 필터 이름을 입력하세요:', label);
        if (!name || !name.trim()) return;
        let list = [];
        try { list = JSON.parse(localStorage.getItem(MAIN_SAVED_KEY) || '[]'); } catch { list = []; }
        list.unshift({
          name: name.trim().slice(0, 24),
          nlQuery: state.nlQuery,
          region: state.region,
          propertyType: state.propertyType,
          maxPrice: state.maxPrice,
          source: state.source,
          grades: state.grades,
          includeZones: Array.isArray(state.includeZones) ? state.includeZones.slice() : [],
          excludeZones: Array.isArray(state.excludeZones) ? state.excludeZones.slice() : [],
        });
        localStorage.setItem(MAIN_SAVED_KEY, JSON.stringify(list.slice(0, 6)));
        renderMainSavedFilters();
        showToast(`나만의 필터 "${name.trim()}" 저장 완료!`, 'success');
      });
    }
    const mainSavedBox = document.getElementById('mainSavedFilterChips');
    if (mainSavedBox) {
      mainSavedBox.addEventListener('click', (e) => {
        const applyBtn = e.target.closest('[data-apply-main-filter]');
        const delBtn = e.target.closest('[data-del-main-filter]');
        let list = [];
        try { list = JSON.parse(localStorage.getItem(MAIN_SAVED_KEY) || '[]'); } catch { list = []; }
        if (delBtn) {
          list.splice(Number(delBtn.dataset.delMainFilter), 1);
          localStorage.setItem(MAIN_SAVED_KEY, JSON.stringify(list));
          renderMainSavedFilters();
          return;
        }
        if (applyBtn) {
          const f = list[Number(applyBtn.dataset.applyMainFilter)];
          if (!f) return;
          state.nlQuery = f.nlQuery || '';
          state.region = f.region || '';
          state.propertyType = f.propertyType || '';
          state.maxPrice = f.maxPrice || '';
          state.source = f.source || '';
          state.grades = f.grades || '';
          state.includeZones = Array.isArray(f.includeZones) ? f.includeZones.slice() : [];
          state.excludeZones = Array.isArray(f.excludeZones) ? f.excludeZones.slice() : [];
          if (el.nlSearchInput) el.nlSearchInput.value = state.nlQuery;
          if (el.regionSelect) el.regionSelect.value = state.region;
          if (el.propertyTypeSelect) el.propertyTypeSelect.value = state.propertyType;
          if (el.maxPriceSelect) el.maxPriceSelect.value = state.maxPrice;
          if (el.sourceSelect) el.sourceSelect.value = state.source;
          if (mainRegionChips) {
            mainRegionChips.querySelectorAll('button[data-quick-region]').forEach((b) => {
              b.classList.toggle('active', (b.dataset.quickRegion || '') === state.region);
            });
          }
          loadProperties();
        }
      });
    }

    const btnPrevPage = document.getElementById('btnPagePrev');
    const btnNextPage = document.getElementById('btnPageNext');
    if (btnPrevPage) {
      btnPrevPage.addEventListener('click', () => {
        if ((state.currentPage || 1) > 1) {
          state.currentPage -= 1;
          loadProperties({ keepPage: true });
          window.scrollTo({ top: 0, behavior: 'smooth' });
        }
      });
    }
    if (btnNextPage) {
      btnNextPage.addEventListener('click', () => {
        const totalPages = Math.max(1, Number(state.totalPages || 1));
        if ((state.currentPage || 1) < totalPages) {
          state.currentPage = (state.currentPage || 1) + 1;
          loadProperties({ keepPage: true });
          window.scrollTo({ top: 0, behavior: 'smooth' });
        }
      });
    }

    // v28 Madang/Misgo Collapsible Admin Tray + PDF Drawer + Left Filter Controls
    const btnAdminTray = document.getElementById('btnToggleAdminTray');
    const adminDrawer = document.getElementById('adminToolsDrawer');
    if (btnAdminTray && adminDrawer) {
      btnAdminTray.addEventListener('click', () => {
        const willOpen = adminDrawer.classList.contains('hidden');
        adminDrawer.classList.toggle('hidden', !willOpen);
        btnAdminTray.setAttribute('aria-expanded', String(willOpen));
      });
    }

    const btnPdfToggle = document.getElementById('btnTogglePdfBar');
    const pdfDrawer = document.getElementById('pdfUploadDrawer');
    if (btnPdfToggle && pdfDrawer) {
      btnPdfToggle.addEventListener('click', () => {
        pdfDrawer.classList.toggle('hidden');
      });
      window.addEventListener('dragenter', (ev) => {
        if (ev.dataTransfer && Array.from(ev.dataTransfer.types || []).includes('Files')) {
          pdfDrawer.classList.remove('hidden');
        }
      });
    }

    document.getElementById('btnSidebarReset')?.addEventListener('click', () => {
      resetAllFilters();
      syncMisgoSidebarControls();
    });

    document.querySelectorAll('#quickPtypeGroup .mf-chip').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.propertyType = btn.dataset.quickPtype || '';
        if (el.propertyTypeSelect) el.propertyTypeSelect.value = state.propertyType;
        syncMisgoSidebarControls();
        loadProperties();
      });
    });

    document.querySelectorAll('#quickPriceGroup .mf-chip').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.maxPrice = btn.dataset.quickPrice || '';
        if (el.maxPriceSelect) el.maxPriceSelect.value = state.maxPrice;
        syncMisgoSidebarControls();
        loadProperties();
      });
    });

    document.getElementById('chkQuickNoShare')?.addEventListener('change', (e) => {
      state.shareFilter = e.target.checked ? 'exclude_share' : 'all';
      if (el.shareFilterSelect) el.shareFilterSelect.value = state.shareFilter;
      loadProperties();
    });

    document.getElementById('chkQuickNoBlind')?.addEventListener('change', (e) => {
      state.roadStatus = e.target.checked ? 'exclude_blind' : '';
      if (e.target.checked) {
        const c2 = document.getElementById('chkQuickCarRoad');
        if (c2) c2.checked = false;
      }
      if (el.roadStatusSelect) el.roadStatusSelect.value = state.roadStatus;
      loadProperties();
    });

    document.getElementById('chkQuickCarRoad')?.addEventListener('change', (e) => {
      state.roadStatus = e.target.checked ? '접도(차량가능)' : '';
      if (e.target.checked) {
        const c1 = document.getElementById('chkQuickNoBlind');
        if (c1) c1.checked = false;
      }
      if (el.roadStatusSelect) el.roadStatusSelect.value = state.roadStatus;
      loadProperties();
    });

    document.getElementById('chkQuickNoNongchi')?.addEventListener('change', (e) => {
      state.farmlandCert = e.target.checked ? 'false' : '';
      if (el.farmlandCertSelect) el.farmlandCertSelect.value = state.farmlandCert;
      loadProperties();
    });

    document.querySelectorAll('#quickShareFilterGroup .qshare-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        const nextShare = btn.dataset.qshare || 'all';
        if (window.PrecisionFilterUI && typeof window.PrecisionFilterUI.getSnapshot === 'function') {
          const snap = window.PrecisionFilterUI.getSnapshot();
          snap.shareFilter = nextShare;
          syncStateFromPrecisionSidebar(snap);
        } else {
          state.shareFilter = nextShare;
          if (el.shareFilterSelect) el.shareFilterSelect.value = nextShare;
        }
        state.currentPage = 1;
        if (window.PrecisionFilterUI && typeof window.PrecisionFilterUI.syncFromExternal === 'function') {
          window.PrecisionFilterUI.syncFromExternal({ shareFilter: nextShare });
        }
        syncMisgoSidebarControls();
        loadProperties();
      });
    });

    document.querySelectorAll('#quickSortTabs .sort-tab').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (btn.dataset.sortReset === '1') {
          state.sortBy = 'grade_price';
        } else {
          const firstKey = btn.dataset.first || 'grade_price';
          const secondKey = btn.dataset.second || 'grade_price';
          const cur = state.sortBy || 'grade_price';
          const isCurFirst = cur === firstKey || (firstKey === 'sale_date_asc' && cur === 'sale_date');
          if (!isCurFirst && cur !== secondKey) {
            state.sortBy = firstKey;       // 1st click: primary direction
          } else if (isCurFirst) {
            state.sortBy = secondKey;      // 2nd click: reversed direction
          } else {
            state.sortBy = 'grade_price';  // 3rd click: reset to default (원래대로)
          }
        }
        state.currentPage = 1;
        if (el.sortSelect) el.sortSelect.value = state.sortBy;
        syncMisgoSidebarControls();
        loadProperties();
      });
    });

    // Global bridge for Left-Sidebar Precision Filter (precision_filter.js)
    window.applyPrecisionFilter = (f) => {
      if (!f || typeof f !== 'object') return;
      state.currentPage = 1;
      syncStateFromPrecisionSidebar(f);
      syncMisgoSidebarControls();
      if (state.activeTab === 'closed' && state.statusMode === '진행중') {
        switchTab('search', { skipLoad: true });
      }
      loadProperties();
    };

    if (window.PrecisionFilterUI) {
      window.PrecisionFilterUI.init();
    }

    // Background Auto-Enricher Status Pill & Toggle
    const btnToggleEnricher = document.getElementById('btnToggleEnricher');
    if (btnToggleEnricher) {
      btnToggleEnricher.addEventListener('click', async () => {
        btnToggleEnricher.disabled = true;
        try {
          const activeRegion = String((state.filters && state.filters.region) || '').trim();
          const startUrl = activeRegion
            ? `/api/enricher/start?region=${encodeURIComponent(activeRegion)}`
            : '/api/enricher/start';
          const endpoint = state.enricher.running ? '/api/enricher/stop' : startUrl;
          const res = await apiFetch(endpoint, { method: 'POST' });
          showToast(
            (res && res.message) || (state.enricher.running ? '백그라운드 자동보강 중지를 요청했습니다.' : '백그라운드 사진·서류 자동보강을 시작했습니다.'),
            'success'
          );
          await pollEnricherStatus();
        } catch (err) {
          showToast(`자동보강 제어 오류: ${err.message}`, 'warning');
        } finally {
          btnToggleEnricher.disabled = false;
        }
      });
    }

    const btnAiReport = document.getElementById('btnAiReportDetail');
    if (btnAiReport) {
      btnAiReport.addEventListener('click', async () => {
        const prop = state.selectedDetail || state.currentDetail;
        if (!prop || !prop.id) return;
        const origText = btnAiReport.textContent;
        btnAiReport.disabled = true;
        btnAiReport.textContent = '🤖 AI 다차원 심층 권리분석 중...';
        try {
          let res = null;
          try {
            res = await apiFetch(`/api/properties/${prop.id}/deep-ai-report`, { method: 'POST' });
          } catch (deepErr) {
            // Fallback to legacy /ai-report only if endpoint not found
            if (String(deepErr && deepErr.message || '').includes('404')) {
              res = await apiFetch(`/api/properties/${prop.id}/ai-report`, { method: 'POST' });
            } else {
              throw deepErr;
            }
          }
          if (res.property && (
            res.property.signal_grade !== prop.signal_grade ||
            res.property.road_status !== prop.road_status
          )) {
            state.selectedDetail = res.property;
            state.currentDetail = res.property;
            renderPropertyDetail(res.property);
          }
          if (res.parcel_intel) {
            renderDetailParcelIntelCard(res.parcel_intel, state.selectedDetail || prop);
          } else if (res.road_legal_audit && res.road_legal_audit.ok) {
            state.currentRoadAudit = res.road_legal_audit;
            renderRoadLegalAuditCard(res.road_legal_audit);
          }
          const secSignal = document.getElementById('sec-signal');
          if (secSignal) {
            let box = document.getElementById('aiDeepReportBox');
            if (!box) {
              box = document.createElement('div');
              box.id = 'aiDeepReportBox';
              box.style.cssText = 'background:#f0f9ff;border:1.5px solid #38bdf8;border-radius:12px;padding:16px 18px;margin-bottom:16px;';
              secSignal.insertBefore(box, secSignal.children[1] || null);
            }
            const isLive = Boolean(res.live_ai);
            const badgeStyle = isLive
              ? 'background:#059669;color:#fff;'
              : 'background:#fef3c7;color:#92400e;';
            const lawsArr = Array.isArray(res.applicable_laws) ? res.applicable_laws : [];
            const lawsStripHtml = lawsArr.length
              ? `<div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:10px;padding-top:10px;border-top:1px dashed #bae6fd;">
                   ${lawsArr.map((lw) => {
                     const lbl = `${lw.law || lw.name || '법령'}${lw.article ? ' ' + lw.article : ''}`;
                     const href = lw.law_url || lw.url || `https://www.law.go.kr/lsSc.do?query=${encodeURIComponent(lbl)}`;
                     return `<a class="parcel-law-link" href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer" title="${escapeHtml(lw.reason || '')}">⚖️ ${escapeHtml(lbl)} ↗</a>`;
                   }).join('')}
                 </div>`
              : '';
            box.innerHTML = `
              <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;gap:8px;flex-wrap:wrap;">
                <strong style="color:#0369a1;font-size:14.5px;">🤖 AI 다차원 심층 권리·도로·허가·수익 분석 리포트</strong>
                <span style="font-size:11.5px;${badgeStyle}padding:3px 10px;border-radius:999px;font-weight:700;">${escapeHtml(res.provider || 'AI')}</span>
              </div>
              <div class="ai-md-body">${renderRichMarkdown(res.report || '')}</div>
              ${lawsStripHtml}
            `;
            box.scrollIntoView({ behavior: 'smooth', block: 'center' });
          }
          showToast(`AI 심층 분석 완료 (${res.provider || 'AI'})`, 'success');
        } catch (err) {
          showToast(`AI 분석 실패: ${err.message}`, 'error');
        } finally {
          btnAiReport.disabled = false;
          btnAiReport.textContent = origText;
        }
      });
    }

    // Delegated handler for Interactive Property Q&A ("💬 이 물건에 대해 AI에게 물어보기")
    const propQaHistMap = new Map();
    async function submitPropQuestion(propId, questionText) {
      const q = String(questionText || '').trim();
      if (!propId || !q) return;
      const histBox = document.getElementById('propAskHistory');
      const inputEl = document.getElementById('propAskInput');
      const btnEl = document.getElementById('btnPropAskSubmit');
      if (!histBox) return;

      const histArr = propQaHistMap.get(propId) || [];
      histBox.classList.remove('hidden');
      const userDiv = document.createElement('div');
      userDiv.className = 'prop-qa-msg is-user';
      userDiv.textContent = q;
      histBox.appendChild(userDiv);

      const loadDiv = document.createElement('div');
      loadDiv.className = 'prop-qa-msg is-ai';
      loadDiv.innerHTML = '⏳ 이 물건의 용도지역·규제·조례·실전 해결 기준을 바탕으로 답변 작성 중...';
      histBox.appendChild(loadDiv);
      histBox.scrollTop = histBox.scrollHeight;

      if (inputEl) inputEl.value = '';
      if (btnEl) btnEl.disabled = true;

      try {
        const res = await apiFetch(`/api/properties/${propId}/ask-ai`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ question: q, history: histArr }),
        });
        const ans = (res && res.answer) || '답변을 생성하지 못했습니다.';
        const prov = (res && res.provider) || 'AI';
        loadDiv.innerHTML = `<div class="prop-qa-provider">🤖 ${escapeHtml(prov)}</div><div class="ai-md-body">${renderRichMarkdown(ans)}</div>`;
        histArr.push({ role: 'user', content: q });
        histArr.push({ role: 'assistant', content: ans.slice(0, 600) });
        propQaHistMap.set(propId, histArr.slice(-8));
        histBox.scrollTop = histBox.scrollHeight;
      } catch (err) {
        loadDiv.innerHTML = `<span style="color:#b91c1c;">질문 처리 중 오류가 발생했습니다: ${escapeHtml(err.message || '오류')}</span>`;
      } finally {
        if (btnEl) btnEl.disabled = false;
      }
    }

    document.addEventListener('click', (e) => {
      const chip = e.target && e.target.closest ? e.target.closest('.prop-qa-chip') : null;
      if (!chip) return;
      const form = document.getElementById('propAskForm');
      const pid = Number((form && form.dataset.propId) || (state.selectedDetail && state.selectedDetail.id) || 0);
      const qText = chip.getAttribute('data-ask') || '';
      if (pid && qText) submitPropQuestion(pid, qText);
    });

    document.addEventListener('submit', (e) => {
      const form = e.target && e.target.id === 'propAskForm' ? e.target : null;
      if (!form) return;
      e.preventDefault();
      const pid = Number(form.dataset.propId || (state.selectedDetail && state.selectedDetail.id) || 0);
      const inputEl = document.getElementById('propAskInput');
      if (pid && inputEl && inputEl.value.trim()) {
        submitPropQuestion(pid, inputEl.value.trim());
      }
    });

    const btnSyncCourtDocs = document.getElementById('btnSyncCourtDocsDetail');
    if (btnSyncCourtDocs) {
      btnSyncCourtDocs.addEventListener('click', async () => {
        const prop = state.selectedDetail || state.currentDetail;
        if (!prop || !prop.id) return;
        const isOnbidCur = String(prop.source || '').includes('온비드') || String(prop.case_number || '').startsWith('온비드');
        const origText = btnSyncCourtDocs.textContent;
        btnSyncCourtDocs.disabled = true;
        btnSyncCourtDocs.textContent = isOnbidCur ? '온비드 명세서·등기·지분 동기화 중...' : '대법원 서류·사진 수집 중...';
        try {
          const endpoint = isOnbidCur
            ? `/api/properties/${prop.id}/sync-onbid-docs?force=true`
            : `/api/properties/${prop.id}/sync-court-docs?force=true`;
          const res = await apiFetch(endpoint, { method: 'POST' });
          if (!res.ok) {
            showToast(res.error || res.message || '서류 자동 수집 실패', 'warn');
          } else {
            showToast(
              res.message || (isOnbidCur ? '온비드 재산명세서·등기·지분 동기화 완료!' : '대법원 서류·사진 자동 수집 완료!'),
              'success'
            );
            await selectProperty(prop.id);
          }
        } catch (err) {
          showToast(`서류 수집 오류: ${err.message}`, 'error');
        } finally {
          btnSyncCourtDocs.disabled = false;
          btnSyncCourtDocs.textContent = origText;
        }
      });
    }

    const btnGovEnrich = document.getElementById('btnGovEnrichDetail');
    if (btnGovEnrich) {
      btnGovEnrich.addEventListener('click', async () => {
        const prop = state.selectedDetail || state.currentDetail;
        if (!prop || !prop.id) return;
        const origText = btnGovEnrich.textContent;
        btnGovEnrich.disabled = true;
        btnGovEnrich.textContent = '공공 API 실조회 중...';
        try {
          const res = await apiFetch(`/api/gov/enrich/${prop.id}`, { method: 'POST' });
          if (!res.ok) {
            showToast(res.message || '공공데이터 API 키를 확인해 주세요.', 'warn');
          } else {
            const en = res.enrichment || {};
            const summaryParts = [];
            if (en.road_legal_audit && en.road_legal_audit.ok) summaryParts.push(en.road_legal_audit.verdict_label);
            if (en.vworld && en.vworld.ok) summaryParts.push('좌표·PNU 갱신');
            if (en.building_ledger && en.building_ledger.ok) summaryParts.push(en.building_ledger.is_violation ? '위반건축물 포착!' : '건축물대장 정상');
            if (en.land_characteristics && en.land_characteristics.ok) summaryParts.push(`지목:${en.land_characteristics.jimok || '-'}`);
            if (en.real_trades && en.real_trades.ok) summaryParts.push(`실거래 ${en.real_trades.trades.length}건`);
            showToast(
              summaryParts.length ? `공공데이터 실조회 완료: ${summaryParts.join(' · ')}` : (res.message || '공공데이터 조회 완료'),
              'success',
            );
            if (res.property) {
              state.selectedDetail = res.property;
              state.currentDetail = res.property;
              renderPropertyDetail(res.property);
              if (en.road_legal_audit && en.road_legal_audit.ok) {
                state.currentRoadAudit = en.road_legal_audit;
                renderRoadLegalAuditCard(en.road_legal_audit);
              }
              loadProperties();
            }
          }
        } catch (err) {
          showToast(`공공데이터 조회 실패: ${err.message}`, 'error');
        } finally {
          btnGovEnrich.disabled = false;
          btnGovEnrich.textContent = origText;
        }
      });
    }
    el.btnCloseSettings.addEventListener('click', closeSettingsModal);
    el.btnCancelSettings.addEventListener('click', closeSettingsModal);
    el.settingsForm.addEventListener('submit', handleSaveSettings);
    el.settingsModal.addEventListener('click', (e) => {
      if (e.target === el.settingsModal) closeSettingsModal();
    });

    // Global Smart External Portal Auto-Copy on Click
    document.addEventListener('click', (e) => {
      const smartLink = e.target.closest('a[data-autocopy]');
      if (!smartLink) return;
      const copyText = smartLink.dataset.autocopy || '';
      const toastMsg = smartLink.dataset.autocopyToast || '';
      if (copyText) {
        copyToClipboard(copyText, '주소가', toastMsg);
      }
    });

    // Unified Report Viewer & Photo Lightbox Modal Controls
    el.btnCloseLightbox.addEventListener('click', closePhotoLightbox);
    el.photoLightbox.addEventListener('click', (e) => {
      if (e.target === el.photoLightbox) closePhotoLightbox();
    });
    el.btnLightboxPrev.addEventListener('click', () => setLightboxIndex(state.lightbox.index - 1));
    el.btnLightboxNext.addEventListener('click', () => setLightboxIndex(state.lightbox.index + 1));
    el.btnLightboxZoomIn.addEventListener('click', () => setLightboxZoom(state.lightbox.zoom + 0.25));
    el.btnLightboxZoomOut.addEventListener('click', () => setLightboxZoom(state.lightbox.zoom - 0.25));
    el.btnLightboxZoomReset.addEventListener('click', () => setLightboxZoom(1.0));
    el.btnLightboxEmptyUpload.addEventListener('click', () => el.lightboxPhotoFileInput.click());

    el.lightboxPhotoFileInput.addEventListener('change', async () => {
      const file = el.lightboxPhotoFileInput.files && el.lightboxPhotoFileInput.files[0];
      if (!file || !state.lightbox.propId) return;
      try {
        await handleUploadPropertyPhoto(state.lightbox.propId, file);
      } finally {
        el.lightboxPhotoFileInput.value = '';
      }
    });

    el.lightboxThumbStrip.addEventListener('click', (e) => {
      const uploadBtn = e.target.closest('[data-lb-upload]');
      if (uploadBtn) {
        el.lightboxPhotoFileInput.click();
        return;
      }
      const thumbBtn = e.target.closest('.lightbox-thumb-item[data-lb-idx]');
      if (thumbBtn) {
        setLightboxIndex(Number(thumbBtn.dataset.lbIdx));
      }
    });

    // Mode 2: Inline Map Controls & Nearby Jump
    el.btnLightboxMapRecenter.addEventListener('click', () => {
      if (!state.lightbox.prop) return;
      const [lat, lng] = getItemCoords(state.lightbox.prop);
      if (state.lightbox.inlineMap) {
        state.lightbox.inlineMap.setView([lat, lng], 13, { animate: true });
      }
    });

    el.btnLightboxMapFullTab.addEventListener('click', () => {
      const propId = state.lightbox.propId;
      if (!propId) return;
      closePhotoLightbox();
      switchTab('map', { focusPropId: propId });
    });

    el.lightboxInlineMapCanvas.addEventListener('click', (e) => {
      const jumpEl = e.target.closest('[data-modal-map-jump]');
      if (!jumpEl) return;
      const targetId = Number(jumpEl.dataset.modalMapJump);
      if (!targetId) return;
      closePhotoLightbox();
      selectProperty(targetId);
    });

    // Mode 3: Inline PDF Document Viewer Controls & Upload
    el.lightboxDocSelect.addEventListener('change', () => {
      state.lightbox.docIndex = Number(el.lightboxDocSelect.value || 0);
      renderLightboxDocViewer(state.lightbox.prop, state.lightbox.docType);
    });

    el.btnLightboxDocUpload.addEventListener('click', () => el.lightboxDocFileInput.click());
    el.btnLightboxDocEmptyUpload.addEventListener('click', (e) => {
      e.stopPropagation();
      el.lightboxDocFileInput.click();
    });
    el.lightboxDocDropzone.addEventListener('click', () => el.lightboxDocFileInput.click());
    el.lightboxDocDropzone.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        el.lightboxDocFileInput.click();
      }
    });
    ['dragenter', 'dragover'].forEach((evt) => {
      el.lightboxDocDropzone.addEventListener(evt, (e) => {
        e.preventDefault();
        e.stopPropagation();
        el.lightboxDocDropzone.classList.add('drag-over');
      });
    });
    ['dragleave', 'drop'].forEach((evt) => {
      el.lightboxDocDropzone.addEventListener(evt, (e) => {
        e.preventDefault();
        e.stopPropagation();
        el.lightboxDocDropzone.classList.remove('drag-over');
      });
    });
    el.lightboxDocDropzone.addEventListener('drop', (e) => {
      const file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (file && state.lightbox.propId) {
        handleUploadPropertyDocument(state.lightbox.propId, state.lightbox.docType, file);
      }
    });

    el.lightboxDocFileInput.addEventListener('change', async () => {
      const file = el.lightboxDocFileInput.files && el.lightboxDocFileInput.files[0];
      if (!file || !state.lightbox.propId) return;
      try {
        await handleUploadPropertyDocument(state.lightbox.propId, state.lightbox.docType, file);
      } finally {
        el.lightboxDocFileInput.value = '';
      }
    });

    el.lightboxSidebar.addEventListener('click', (e) => {
      const actionBtn = e.target.closest('button[data-lb-action]');
      if (!actionBtn) return;
      const act = actionBtn.dataset.lbAction;
      if (act === 'mode-photo') {
        setReportViewerMode('photo');
      } else if (act === 'mode-map') {
        setReportViewerMode('map');
      } else if (act === 'mode-doc') {
        setReportViewerMode('doc', actionBtn.dataset.lbDoctype || '매각물건명세서');
      } else if (act === 'upload-photo') {
        el.lightboxPhotoFileInput.click();
      }
    });

    // Global Keyboard Navigation (Unified Report Viewer, Settings Modal, Map Filter Drawer, Detail View)
    document.addEventListener('keydown', (e) => {
      if (state.lightbox.open) {
        if (e.key === 'Escape') {
          e.preventDefault();
          closePhotoLightbox();
        } else if (state.lightbox.mode === 'photo') {
          if (e.key === 'ArrowLeft') {
            e.preventDefault();
            setLightboxIndex(state.lightbox.index - 1);
          } else if (e.key === 'ArrowRight') {
            e.preventDefault();
            setLightboxIndex(state.lightbox.index + 1);
          } else if (e.key === '+' || e.key === '=') {
            e.preventDefault();
            setLightboxZoom(state.lightbox.zoom + 0.25);
          } else if (e.key === '-' || e.key === '_') {
            e.preventDefault();
            setLightboxZoom(state.lightbox.zoom - 0.25);
          } else if (e.key === '0') {
            e.preventDefault();
            setLightboxZoom(1.0);
          }
        }
        return;
      }

      if (e.key !== 'Escape') return;
      const luModal = document.getElementById('landUseInlineModal');
      if (luModal) {
        luModal.remove();
        return;
      }
      if (!el.settingsModal.classList.contains('hidden')) {
        closeSettingsModal();
      } else if (el.mapFilterDrawer && !el.mapFilterDrawer.classList.contains('hidden')) {
        closeMapFilterDrawer();
      } else if (state.detailOpen) {
        closeDetailPage();
      }
    });
  }

  /* ------------------------------------------------------------------------
     24/7 Official MOLIT VWorld Land-Use Plan Viewer (Replaces eum.go.kr KRAS code:-1 blanks)
     ------------------------------------------------------------------------ */

  function renderLandUseTableHtml(d) {
    if (!d || !d.ok) {
      return `
        <div style="padding:14px;background:#fef2f2;border:1px solid #fca5a5;border-radius:10px;color:#991b1b;font-size:12.8px;">
          <strong>⚠️ 토지이용계획 조회 안내:</strong> ${escapeHtml((d && d.error) || '데이터를 불러오지 못했습니다.')}
          ${d && d.eum_url ? `<div style="margin-top:8px;"><a href="${escapeHtml(d.eum_url)}" target="_blank" rel="noopener noreferrer" class="btn btn-outline btn-sm">토지이음 원문 사이트 열기 ↗</a></div>` : ''}
        </div>
      `;
    }
    const areaPy = d.area_m2 ? `${Number(d.area_m2).toLocaleString('ko-KR')}㎡ (${(Number(d.area_m2) / 3.3058).toFixed(1)}평)` : '-';
    const priceStr = d.official_price_m2
      ? `${Number(d.official_price_m2).toLocaleString('ko-KR')}원/㎡${d.official_price_year ? ` (${escapeHtml(d.official_price_year)}년 기준)` : ''}`
      : '정보 미기재';
    const prpos = [d.prpos_area_1, d.prpos_area_2 && d.prpos_area_2 !== '지정되지않음' ? d.prpos_area_2 : ''].filter(Boolean).join(' · ') || '정보 미기재';
    const topo = [d.topography_height, d.topography_form].filter(Boolean).join(' / ') || '-';
    const roadDanger = /맹지|세로한면\(불\)|세로각지\(불\)/.test(String(d.road_side || ''));
    const zones = Array.isArray(d.zones) ? d.zones : [];
    const zonesHtml = zones.length
      ? zones.map((z) => {
          const stColor = z.status === '포함' ? 'background:#dbeafe;color:#1d4ed8;' : (z.status === '저촉' ? 'background:#fef3c7;color:#92400e;' : 'background:#f1f5f9;color:#475569;');
          return `<span style="display:inline-flex;align-items:center;gap:4px;padding:3px 9px;border-radius:6px;font-size:12px;font-weight:700;border:1px solid #e2e8f0;${stColor}">${escapeHtml(z.name)} <em style="font-style:normal;font-size:10.5px;opacity:.85;">(${escapeHtml(z.status)})</em></span>`;
        }).join('')
      : '<span style="color:#64748b;">지정된 추가 지역·지구 없음</span>';

    return `
      <div style="border:1px solid #cbd5e1;border-radius:10px;overflow:hidden;background:#ffffff;">
        <table style="width:100%;border-collapse:collapse;font-size:12.8px;">
          <tbody>
            <tr style="border-bottom:1px solid #e2e8f0;">
              <th style="width:125px;padding:9px 12px;background:#f8fafc;color:#475569;text-align:left;font-weight:700;">소재지 (PNU)</th>
              <td colspan="3" style="padding:9px 12px;color:#0f172a;font-weight:700;">
                ${escapeHtml(d.address || '-')}
                <span style="margin-left:8px;font-size:11px;font-weight:600;color:#64748b;background:#f1f5f9;padding:2px 7px;border-radius:4px;">PNU ${escapeHtml(d.pnu || '')}</span>
              </td>
            </tr>
            <tr style="border-bottom:1px solid #e2e8f0;">
              <th style="padding:9px 12px;background:#f8fafc;color:#475569;text-align:left;font-weight:700;">지목 / 이용상황</th>
              <td style="padding:9px 12px;color:#0f172a;font-weight:700;">${escapeHtml(d.jimok || '-')}${d.land_use_sitn ? ` (${escapeHtml(d.land_use_sitn)})` : ''}</td>
              <th style="width:115px;padding:9px 12px;background:#f8fafc;color:#475569;text-align:left;font-weight:700;">토지 면적</th>
              <td style="padding:9px 12px;color:#0f172a;font-weight:700;">${escapeHtml(areaPy)}</td>
            </tr>
            <tr style="border-bottom:1px solid #e2e8f0;">
              <th style="padding:9px 12px;background:#f8fafc;color:#475569;text-align:left;font-weight:700;">용도지역</th>
              <td style="padding:9px 12px;color:#1d4ed8;font-weight:800;">${escapeHtml(prpos)}</td>
              <th style="padding:9px 12px;background:#f8fafc;color:#475569;text-align:left;font-weight:700;">개별공시지가</th>
              <td style="padding:9px 12px;color:#0f172a;font-weight:700;">${escapeHtml(priceStr)}</td>
            </tr>
            <tr style="border-bottom:1px solid #e2e8f0;">
              <th style="padding:9px 12px;background:#f8fafc;color:#475569;text-align:left;font-weight:700;">도로접면 (공부)</th>
              <td style="padding:9px 12px;font-weight:800;color:${roadDanger ? '#dc2626' : '#047857'};">${escapeHtml(d.road_side || '정보 미기재')}${roadDanger ? ' (차량통행 불가/맹지 주의)' : ''}</td>
              <th style="padding:9px 12px;background:#f8fafc;color:#475569;text-align:left;font-weight:700;">지형 (고저/형상)</th>
              <td style="padding:9px 12px;color:#334155;">${escapeHtml(topo)}</td>
            </tr>
            <tr>
              <th style="padding:10px 12px;background:#f8fafc;color:#475569;text-align:left;font-weight:700;vertical-align:top;">지역·지구등<br/>지정여부 (${zones.length}건)</th>
              <td colspan="3" style="padding:10px 12px;">
                <div style="display:flex;flex-wrap:wrap;gap:6px;">${zonesHtml}</div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    `;
  }

  async function loadInlineLandUseSection(propId) {
    const box = document.getElementById('detailInlineLandUseBox');
    if (!box || !propId) return;
    try {
      const data = await apiFetch(`/api/properties/${propId}/land-use`);
      const curBox = document.getElementById('detailInlineLandUseBox');
      if (!curBox) return;
      curBox.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:8px;">
          <strong style="color:#0f172a;font-size:13.3px;">🗺 국토부 VWorld 공식 토지이용계획 (24시간 실시간 열람)</strong>
          <div style="display:inline-flex;gap:6px;">
            ${data.eum_url ? `<a href="${escapeHtml(data.eum_url)}" target="_blank" rel="noopener noreferrer" class="btn btn-outline btn-sm" style="font-size:11.5px;padding:3px 9px;">토지이음 원문 ↗</a>` : ''}
            <button type="button" class="btn btn-primary btn-sm" style="font-size:11.5px;padding:3px 9px;" onclick="window.openLandUseModal(${propId});">크게 보기</button>
          </div>
        </div>
        ${renderLandUseTableHtml(data)}
      `;
    } catch (err) {
      const curBox = document.getElementById('detailInlineLandUseBox');
      if (curBox) curBox.innerHTML = `<span style="color:#b91c1c;">토지이용계획 조회 실패: ${escapeHtml(err.message)}</span>`;
    }
  }

  window.openLandUseModal = async function openLandUseModal(propId) {
    const existing = document.getElementById('landUseInlineModal');
    if (existing) existing.remove();

    const backdrop = document.createElement('div');
    backdrop.id = 'landUseInlineModal';
    backdrop.style.cssText = 'position:fixed;inset:0;z-index:9999;background:rgba(15,23,42,0.58);display:flex;align-items:center;justify-content:center;padding:18px;';
    backdrop.innerHTML = `
      <div style="background:#ffffff;border-radius:14px;width:100%;max-width:860px;max-height:88vh;display:flex;flex-direction:column;overflow:hidden;box-shadow:0 24px 60px rgba(15,23,42,0.32);">
        <div style="display:flex;justify-content:space-between;align-items:center;padding:14px 18px;border-bottom:1px solid #e2e8f0;background:#f8fafc;">
          <div>
            <strong style="font-size:16px;color:#0f172a;">🗺 토지이용계획 열람 (국토부 공식 24시간 실시간)</strong>
            <div style="font-size:11.5px;color:#64748b;margin-top:2px;">토지이음(eum.go.kr) 시군구 연계 점검(코드:-1) 시에도 국토부 VWorld 공식 데이터로 즉시 조회됩니다.</div>
          </div>
          <button type="button" id="btnCloseLandUseModal" style="border:none;background:#e2e8f0;color:#334155;width:30px;height:30px;border-radius:8px;font-size:18px;font-weight:700;cursor:pointer;">&times;</button>
        </div>
        <div id="landUseModalBody" style="padding:18px;overflow-y:auto;">
          <div style="padding:28px;text-align:center;color:#475569;font-weight:600;">🗺 국토교통부 VWorld 토지특성·토지이용계획 실시간 조회 중...</div>
        </div>
        <div id="landUseModalFoot" style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;padding:12px 18px;border-top:1px solid #e2e8f0;background:#f8fafc;">
          <span style="font-size:11.5px;color:#64748b;">출처: 국토교통부 공간정보오픈플랫폼(VWorld NED)</span>
          <div id="landUseModalLinks" style="display:flex;gap:8px;"></div>
        </div>
      </div>
    `;
    document.body.appendChild(backdrop);

    const closeModal = () => backdrop.remove();
    backdrop.addEventListener('click', (ev) => { if (ev.target === backdrop) closeModal(); });
    backdrop.querySelector('#btnCloseLandUseModal')?.addEventListener('click', closeModal);

    try {
      const data = await apiFetch(`/api/properties/${propId}/land-use`);
      const bodyEl = backdrop.querySelector('#landUseModalBody');
      const linksEl = backdrop.querySelector('#landUseModalLinks');
      if (bodyEl) bodyEl.innerHTML = renderLandUseTableHtml(data);
      if (linksEl) {
        linksEl.innerHTML = `
          ${data.disco_url ? `<a href="${escapeHtml(data.disco_url)}" target="_blank" rel="noopener noreferrer" class="btn btn-outline btn-sm">🏢 디스코(DISCO) 열기 ↗</a>` : ''}
          ${data.eum_url ? `<a href="${escapeHtml(data.eum_url)}" target="_blank" rel="noopener noreferrer" class="btn btn-primary btn-sm">토지이음 원문 사이트 열기 ↗</a>` : ''}
        `;
      }
    } catch (err) {
      const bodyEl = backdrop.querySelector('#landUseModalBody');
      if (bodyEl) bodyEl.innerHTML = `<div style="padding:16px;background:#fef2f2;color:#b91c1c;border-radius:8px;">조회 오류: ${escapeHtml(err.message)}</div>`;
    }
  };

  async function pollEnricherStatus() {
    const pill = document.getElementById('enricherStatusPill');
    const txt = document.getElementById('enricherStatusText');
    const btn = document.getElementById('btnToggleEnricher');
    if (!pill || !txt) return;
    try {
      const resp = await fetch('/api/enricher/status');
      if (!resp.ok) return;
      const st = await resp.json();
      const running = Boolean(st && (st.running || st.is_running || st.active));
      state.enricher.running = running;
      pill.classList.toggle('is-running', running);
      const done = Number(st.processed ?? st.enriched ?? st.done ?? st.enriched_count ?? 0);
      const total = Number(st.total_candidates ?? st.total ?? st.target_count ?? st.pending_total ?? 0);
      const photos = Number(st.photos_added ?? st.photos_fetched ?? 0);
      const docs = Number(st.docs_added ?? st.docs_fetched ?? 0);
      const curCase = String(st.current_case_number || '').trim();
      const cov = st.coverage || {};
      const covSynced = Number(cov.synced_total || 0);
      const covActive = Number(cov.active_total || 0);
      const covPct = Number(cov.coverage_pct || 0);
      const covText = covActive > 0 ? `${covSynced.toLocaleString()}/${covActive.toLocaleString()} (${covPct}%)` : '';
      const regionTag = st.region ? `[${st.region} 우선] ` : '';
      if (running) {
        const prog = total > 0 ? `${done}/${total}` : `${done}건`;
        const extra = (photos || docs) ? ` · 사진+${photos} 서류+${docs}` : '';
        txt.textContent = `${regionTag}서류보강 ${covText ? `${covText} · ` : ''}실행중 (${prog}${extra})`;
        pill.title = curCase
          ? `현재 보강 중: ${curCase} (관심물건·매각임박순)`
          : '백그라운드 사진·서류 자동 보강 실행 중';
        if (btn) btn.textContent = '⏸ 중지';
      } else {
        const reason = String(st.stopped_reason || '');
        const isWarnStop = /CAPTCHA|보안문자|오류|중단/.test(reason);
        const doneHint = covText
          ? ` ${covText}`
          : (done > 0 ? ` (완료 ${done}건 · 사진+${photos})` : '');
        txt.textContent = isWarnStop
          ? `서류보강 중단${doneHint}`
          : `서류보강 대기${doneHint}`;
        pill.title = reason ? `상태: ${reason}` : '백그라운드 사진·서류·지적 자동 보강 엔진 (관심물건·선택지역 우선)';
        if (btn) btn.textContent = '▶ 자동보강 시작';
      }
    } catch {
      // Non-fatal if enricher endpoint not yet mounted
    }
  }

  function initAuthAndBillingUI() {
    const modal = document.getElementById('authModal');
    const btnOpen = document.getElementById('btnOpenAuthModal');
    const btnClose = document.getElementById('btnCloseAuthModal');
    const btnLabel = document.getElementById('authBtnLabel');
    const form = document.getElementById('authForm');
    const tabLogin = document.getElementById('tabAuthLogin');
    const tabReg = document.getElementById('tabAuthRegister');
    const emailEl = document.getElementById('authEmailInput');
    const passEl = document.getElementById('authPasswordInput');
    const nameEl = document.getElementById('authNameInput');
    const errEl = document.getElementById('authErrorMsg');
    const submitBtn = document.getElementById('btnAuthSubmit');
    const loggedBox = document.getElementById('authLoggedInBox');
    const greetEl = document.getElementById('authUserGreeting');
    const planInfoEl = document.getElementById('authUserPlanInfo');
    const logoutBtn = document.getElementById('btnAuthLogout');
    const plansListEl = document.getElementById('billingPlansList');
    if (!modal || !btnOpen || !form) return;

    let authMode = 'login';
    const setMode = (m) => {
      authMode = m;
      if (tabLogin) tabLogin.className = m === 'login' ? 'btn btn-primary btn-sm' : 'btn btn-outline btn-sm';
      if (tabReg) tabReg.className = m === 'register' ? 'btn btn-primary btn-sm' : 'btn btn-outline btn-sm';
      if (nameEl) nameEl.classList.toggle('hidden', m !== 'register');
      if (submitBtn) submitBtn.textContent = m === 'register' ? '회원가입하기' : '로그인하기';
      if (errEl) errEl.textContent = '';
    };

    const renderUser = (user) => {
      if (user && user.email) {
        if (btnLabel) btnLabel.textContent = `👤 ${user.display_name || user.email.split('@')[0]}`;
        if (loggedBox) loggedBox.classList.remove('hidden');
        if (form) form.classList.add('hidden');
        if (greetEl) greetEl.textContent = `${user.display_name || user.email}님 환영합니다`;
        if (planInfoEl) planInfoEl.textContent = `이메일: ${user.email} · 현재 플랜: ${String(user.plan || 'free').toUpperCase()}`;
      } else {
        if (btnLabel) btnLabel.textContent = '👤 로그인';
        if (loggedBox) loggedBox.classList.add('hidden');
        if (form) form.classList.remove('hidden');
      }
    };

    const loadCurrentUser = async () => {
      const tok = localStorage.getItem('auction_auth_token') || '';
      if (!tok) { renderUser(null); return; }
      try {
        const res = await fetch('/api/auth/me', { headers: { Authorization: `Bearer ${tok}` } });
        if (!res.ok) { localStorage.removeItem('auction_auth_token'); renderUser(null); return; }
        const data = await res.json();
        renderUser(data && data.user);
      } catch {
        renderUser(null);
      }
    };

    const loadPlans = async () => {
      if (!plansListEl) return;
      try {
        const res = await apiFetch('/api/billing/plans');
        const plans = (res && res.plans) || [];
        plansListEl.innerHTML = plans.map((p) => (
          `<div style="padding:8px 10px;border:1px solid #e2e8f0;border-radius:8px;background:#f8fafc;">` +
            `<div style="display:flex;justify-content:space-between;font-weight:700;color:#0f172a;">` +
              `<span>${escapeHtml(p.name)}</span>` +
              `<span>${p.price_krw ? `${Number(p.price_krw).toLocaleString()}원` : '무료'}</span>` +
            `</div>` +
            `<div style="font-size:11px;color:#475569;margin-top:3px;">${(p.features || []).map(escapeHtml).join(' · ')}</div>` +
          `</div>`
        )).join('');
      } catch {
        plansListEl.textContent = '요금제 정보를 불러오지 못했습니다.';
      }
    };

    btnOpen.addEventListener('click', () => {
      modal.classList.remove('hidden');
      loadCurrentUser();
      loadPlans();
    });
    if (btnClose) btnClose.addEventListener('click', () => modal.classList.add('hidden'));
    modal.addEventListener('click', (e) => { if (e.target === modal) modal.classList.add('hidden'); });
    if (tabLogin) tabLogin.addEventListener('click', () => setMode('login'));
    if (tabReg) tabReg.addEventListener('click', () => setMode('register'));
    if (logoutBtn) {
      logoutBtn.addEventListener('click', () => {
        localStorage.removeItem('auction_auth_token');
        renderUser(null);
        showToast('로그아웃되었습니다.', 'info');
      });
    }

    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (errEl) errEl.textContent = '';
      const endpoint = authMode === 'register' ? '/api/auth/register' : '/api/auth/login';
      const body = authMode === 'register'
        ? { email: emailEl.value.trim(), password: passEl.value, display_name: (nameEl && nameEl.value.trim()) || '' }
        : { email: emailEl.value.trim(), password: passEl.value };
      try {
        const res = await apiFetch(endpoint, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        if (res && res.access_token) {
          localStorage.setItem('auction_auth_token', res.access_token);
          renderUser(res.user);
          showToast(authMode === 'register' ? '회원가입 및 로그인 완료!' : '로그인되었습니다!', 'success');
        }
      } catch (err) {
        if (errEl) errEl.textContent = err.message || '인증에 실패했습니다.';
      }
    });

    loadCurrentUser();
  }

  /* ------------------------------------------------------------------------
     Init
     ------------------------------------------------------------------------ */

  async function init() {
    applyRightsTooltips();
    bindEvents();
    initAuthAndBillingUI();

    // Browser Back / Forward navigation support (History API)
    window.addEventListener('popstate', (ev) => {
      const target = (ev && ev.state && ev.state.tab) ? ev.state : parseHashHistory();
      const targetTab = target.tab || 'search';
      const targetPropId = target.propId ? Number(target.propId) : null;
      if (targetPropId) {
        if (!state.detailOpen || Number(state.selectedId) !== targetPropId) {
          state.previousViewTab = targetTab;
          selectProperty(targetPropId, { fromHistory: true });
        }
      } else {
        if (state.detailOpen) {
          state.previousViewTab = targetTab;
          closeDetailPage({ fromHistory: true });
        }
        if (state.activeTab !== targetTab) {
          switchTab(targetTab, { fromHistory: true });
        }
      }
    });
    const initRoute = parseHashHistory();
    pushAppHistory(initRoute.tab, initRoute.propId, true);
    if (initRoute.tab && initRoute.tab !== 'search') {
      setTimeout(() => switchTab(initRoute.tab, { fromHistory: true }), 0);
    }
    if (initRoute.propId) {
      setTimeout(() => selectProperty(initRoute.propId, { fromHistory: true }), 120);
    }
    try {
      const mcfg = await apiFetch('/api/map/config');
      state.vworldKey = (mcfg && mcfg.vworld_key) || '';
      state.kakaoMapKey = (mcfg && (mcfg.kakao_map_js_key || mcfg.kakao_map_key)) || '';
      window.__VWORLD_KEY = state.vworldKey;
      window.__KAKAO_MAP_KEY = state.kakaoMapKey;
      if (window.MissgoMapExt && typeof window.MissgoMapExt.setVworldKey === 'function') {
        window.MissgoMapExt.setVworldKey(state.vworldKey);
      }
      if (state.kakaoMapKey && !window.kakao) {
        const s = document.createElement('script');
        s.dataset.redevKakaoSdk = '1';
        s.dataset.kakaoStatus = 'loading';
        s.src = `https://dapi.kakao.com/v2/maps/sdk.js?appkey=${encodeURIComponent(state.kakaoMapKey)}&autoload=false`;
        s.async = true;
        s.onload = () => { s.dataset.kakaoStatus = 'loaded'; };
        s.onerror = () => { s.dataset.kakaoStatus = 'error'; };
        document.head.appendChild(s);
      }
    } catch {
      state.vworldKey = '';
      state.kakaoMapKey = '';
      window.__VWORLD_KEY = '';
      window.__KAKAO_MAP_KEY = '';
    }
    window.__openDetailFromMap = (id) => selectProperty(id);
    await Promise.all([loadRightsMeta(), loadStats(), loadProperties(), pollWatcherStatus(), pollEnricherStatus()]);
    if (state.autoWatch.pollTimer) clearInterval(state.autoWatch.pollTimer);
    state.autoWatch.pollTimer = setInterval(pollWatcherStatus, 6000);
    if (state.enricher.pollTimer) clearInterval(state.enricher.pollTimer);
    state.enricher.pollTimer = setInterval(pollEnricherStatus, 12000);
  }

  document.addEventListener('DOMContentLoaded', init);
})();
