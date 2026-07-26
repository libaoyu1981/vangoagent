package cn.iocoder.yudao.module.mdm.service.shift;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.module.mdm.controller.admin.shift.vo.ShiftImportExcelVO;
import cn.iocoder.yudao.module.mdm.controller.admin.shift.vo.ShiftImportRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.shift.vo.ShiftPageReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.shift.vo.ShiftSaveReqVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.shift.ShiftDO;

import jakarta.validation.Valid;
import java.util.List;

public interface ShiftService {

    Long createShift(@Valid ShiftSaveReqVO createReqVO);

    void updateShift(@Valid ShiftSaveReqVO updateReqVO);

    void deleteShift(Long id);

    void deleteShiftList(List<Long> ids);

    ShiftDO getShift(Long id);

    PageResult<ShiftDO> getShiftPage(ShiftPageReqVO pageReqVO);

    List<ShiftDO> getShiftSimpleList();

    ShiftImportRespVO importShiftList(List<ShiftImportExcelVO> importList, boolean updateSupport);

}
