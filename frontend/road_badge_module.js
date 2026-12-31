/**
 * road_badge_module.js
 * Dedicated UI helper module for road-access status pills, filter detection,
 * and funnel diagnostic formatting.
 */
(function (global) {
  'use strict';

  /**
   * Returns true if the given road_status filter value targets car-accessible roads.
   */
  function isCarRoadFilter(roadStatusVal) {
    return roadStatusVal === '접도(차량가능)' || roadStatusVal === '접도 확인';
  }

  /**
   * Builds pill metadata { text, cls } for a property row's road status,
   * or returns null if no road pill should be rendered.
   */
  function renderRoadPill(item) {
    if (!item) return null;
    const roadStatus = item.road_status || '';
    const roadRaw = item.road_side_raw || '';

    if (roadStatus === '현황도로(사유지 주의)') {
      return {
        text: roadRaw ? '🚨 현황도로(사유지 주의·' + roadRaw + ')' : '🚨 현황도로(사유지 주의)',
        cls: 'tag-warn',
      };
    }

    if (roadStatus === '접도(차량가능)' || roadStatus === '접도 확인') {
      return {
        text: roadRaw ? '접도(차량가능·' + roadRaw + ')' : '접도(차량가능)',
        cls: 'tag-good',
      };
    }

    if (roadStatus === '세로(차량불가)') {
      return {
        text: roadRaw ? '⚠ 세로(차량불가·' + roadRaw + ')' : '⚠ 세로(차량불가)',
        cls: 'tag-road-narrow',
      };
    }

    if (roadStatus === '맹지') {
      return { text: '맹지', cls: 'tag-warn' };
    }

    if (['임야', '토지', '농지'].includes(item.property_type || '')) {
      return { text: '도로 정보 미기재', cls: 'tag-muted' };
    }

    return null;
  }

  /**
   * Formats a clean Korean summary note showing counts of 세로(차량불가),
   * 정보 미기재, and 맹지 from a funnel diagnostic object when present.
   */
  function formatFunnelRoadNote(funnel) {
    if (!funnel || typeof funnel !== 'object') return '';
    const narrowCnt = Number(funnel.road_narrow_count || 0);
    const unknownCnt = Number(funnel.road_unknown_count || 0);
    const blindCnt = Number(funnel.road_blind_count || 0);

    const parts = [];
    if (narrowCnt > 0) {
      parts.push('세로(차량불가) ' + narrowCnt.toLocaleString('ko-KR') + '건');
    }
    if (unknownCnt > 0) {
      parts.push('정보 미기재 ' + unknownCnt.toLocaleString('ko-KR') + '건');
    }
    if (blindCnt > 0) {
      parts.push('맹지 ' + blindCnt.toLocaleString('ko-KR') + '건');
    }
    return parts.join(' · ');
  }

  global.RoadUI = {
    renderRoadPill: renderRoadPill,
    isCarRoadFilter: isCarRoadFilter,
    formatFunnelRoadNote: formatFunnelRoadNote,
  };
})(window);
