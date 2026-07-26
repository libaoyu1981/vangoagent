package cn.iocoder.yudao.module.mdm.service.tank;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.module.mdm.controller.admin.tank.vo.TankImportExcelVO;
import cn.iocoder.yudao.module.mdm.controller.admin.tank.vo.TankImportRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.tank.vo.TankPageReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.tank.vo.TankSaveReqVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.tank.TankDO;

import jakarta.validation.Valid;
import java.util.List;

public interface TankService {

    Long createTank(@Valid TankSaveReqVO createReqVO);

    void updateTank(@Valid TankSaveReqVO updateReqVO);

    void deleteTank(Long id);

    void deleteTankList(List<Long> ids);

    TankDO getTank(Long id);

    PageResult<TankDO> getTankPage(TankPageReqVO pageReqVO);

    List<TankDO> getTankSimpleList();

    TankImportRespVO importTankList(List<TankImportExcelVO> importList, boolean updateSupport);

}
