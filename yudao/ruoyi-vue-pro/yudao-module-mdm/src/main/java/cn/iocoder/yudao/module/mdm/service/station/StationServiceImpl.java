package cn.iocoder.yudao.module.mdm.service.station;

import cn.hutool.core.collection.CollUtil;
import cn.hutool.core.util.StrUtil;
import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.common.util.object.BeanUtils;
import cn.iocoder.yudao.module.mdm.controller.admin.station.vo.StationImportExcelVO;
import cn.iocoder.yudao.module.mdm.controller.admin.station.vo.StationImportRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.station.vo.StationPageReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.station.vo.StationSaveReqVO;
import cn.iocoder.yudao.module.mdm.convert.station.StationConvert;
import cn.iocoder.yudao.module.mdm.dal.dataobject.station.StationDO;
import cn.iocoder.yudao.module.mdm.dal.mysql.station.StationMapper;
import jakarta.annotation.Resource;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.validation.annotation.Validated;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;

import static cn.iocoder.yudao.framework.common.exception.util.ServiceExceptionUtil.exception;
import static cn.iocoder.yudao.module.mdm.enums.ErrorCodeConstants.*;

@Service
@Validated
public class StationServiceImpl implements StationService {

    @Resource
    private StationMapper stationMapper;

    @Override
    public Long createStation(StationSaveReqVO createReqVO) {
        validateStationCodeUnique(null, createReqVO.getStationCode());
        StationDO station = StationConvert.INSTANCE.convert(createReqVO);
        stationMapper.insert(station);
        return station.getId();
    }

    @Override
    public void updateStation(StationSaveReqVO updateReqVO) {
        validateStationExists(updateReqVO.getId());
        validateStationCodeUnique(updateReqVO.getId(), updateReqVO.getStationCode());
        StationDO updateObj = StationConvert.INSTANCE.convert(updateReqVO);
        stationMapper.updateById(updateObj);
    }

    @Override
    public void deleteStation(Long id) {
        validateStationExists(id);
        stationMapper.deleteById(id);
    }

    @Override
    public void deleteStationList(List<Long> ids) {
        stationMapper.deleteBatchIds(ids);
    }

    @Override
    public StationDO getStation(Long id) {
        return stationMapper.selectById(id);
    }

    @Override
    public PageResult<StationDO> getStationPage(StationPageReqVO pageReqVO) {
        return stationMapper.selectPage(pageReqVO);
    }

    @Override
    public List<StationDO> getStationSimpleList() {
        return stationMapper.selectList();
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public StationImportRespVO importStationList(List<StationImportExcelVO> importList, boolean updateSupport) {
        if (CollUtil.isEmpty(importList)) {
            throw exception(STATION_IMPORT_LIST_IS_EMPTY);
        }

        StationImportRespVO respVO = StationImportRespVO.builder()
                .createStationCodes(new ArrayList<>())
                .updateStationCodes(new ArrayList<>())
                .failureStationCodes(new LinkedHashMap<>())
                .build();
        AtomicInteger index = new AtomicInteger(1);
        importList.forEach(importStation -> {
            int currentIndex = index.getAndIncrement();
            if (StrUtil.isBlank(importStation.getStationCode())) {
                respVO.getFailureStationCodes().put("第 " + currentIndex + " 行", "油站编码不能为空");
                return;
            }

            StationDO existStation = stationMapper.selectByStationCode(importStation.getStationCode());
            if (existStation == null) {
                StationDO station = BeanUtils.toBean(importStation, StationDO.class);
                stationMapper.insert(station);
                respVO.getCreateStationCodes().add(importStation.getStationCode());
                return;
            }
            if (!updateSupport) {
                respVO.getFailureStationCodes().put(importStation.getStationCode(), "油站编码已存在");
                return;
            }
            StationDO updateStation = BeanUtils.toBean(importStation, StationDO.class);
            updateStation.setId(existStation.getId());
            stationMapper.updateById(updateStation);
            respVO.getUpdateStationCodes().add(importStation.getStationCode());
        });
        return respVO;
    }

    private void validateStationExists(Long id) {
        if (stationMapper.selectById(id) == null) {
            throw exception(STATION_NOT_EXISTS);
        }
    }

    private void validateStationCodeUnique(Long id, String stationCode) {
        StationDO existing = stationMapper.selectByStationCode(stationCode);
        if (existing != null && !existing.getId().equals(id)) {
            throw exception(STATION_CODE_DUPLICATE, stationCode);
        }
    }

}
