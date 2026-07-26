package cn.iocoder.yudao.module.mdm.service.stationtag;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.module.mdm.controller.admin.stationtagdefine.vo.StationTagDefineImportExcelVO;
import cn.iocoder.yudao.module.mdm.controller.admin.stationtagdefine.vo.StationTagDefineImportRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.stationtagdefine.vo.StationTagDefinePageReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.stationtagdefine.vo.StationTagDefineSaveReqVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.stationtag.StationTagDefineDO;

import jakarta.validation.Valid;
import java.util.List;

public interface StationTagDefineService {

    Long createDefine(@Valid StationTagDefineSaveReqVO createReqVO);

    void updateDefine(@Valid StationTagDefineSaveReqVO updateReqVO);

    void deleteDefine(Long id);

    void deleteDefineList(List<Long> ids);

    StationTagDefineDO getDefine(Long id);

    PageResult<StationTagDefineDO> getDefinePage(StationTagDefinePageReqVO pageReqVO);

    List<StationTagDefineDO> getDefineSimpleList();

    StationTagDefineImportRespVO importDefineList(List<StationTagDefineImportExcelVO> importList, boolean updateSupport);

}
