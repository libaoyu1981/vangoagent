package cn.iocoder.yudao.module.mdm.service.station;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.module.mdm.controller.admin.station.vo.StationImportExcelVO;
import cn.iocoder.yudao.module.mdm.controller.admin.station.vo.StationImportRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.station.vo.StationPageReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.station.vo.StationSaveReqVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.station.StationDO;

import jakarta.validation.Valid;
import java.util.List;

public interface StationService {

    Long createStation(@Valid StationSaveReqVO createReqVO);

    void updateStation(@Valid StationSaveReqVO updateReqVO);

    void deleteStation(Long id);

    void deleteStationList(List<Long> ids);

    StationDO getStation(Long id);

    PageResult<StationDO> getStationPage(StationPageReqVO pageReqVO);

    List<StationDO> getStationSimpleList();

    StationImportRespVO importStationList(List<StationImportExcelVO> importList, boolean updateSupport);

}
