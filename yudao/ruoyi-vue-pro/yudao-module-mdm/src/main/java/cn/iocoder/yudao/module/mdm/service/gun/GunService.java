package cn.iocoder.yudao.module.mdm.service.gun;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.module.mdm.controller.admin.gun.vo.GunImportExcelVO;
import cn.iocoder.yudao.module.mdm.controller.admin.gun.vo.GunImportRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.gun.vo.GunPageReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.gun.vo.GunSaveReqVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.gun.GunDO;

import jakarta.validation.Valid;
import java.util.List;

public interface GunService {

    Long createGun(@Valid GunSaveReqVO createReqVO);

    void updateGun(@Valid GunSaveReqVO updateReqVO);

    void deleteGun(Long id);

    void deleteGunList(List<Long> ids);

    GunDO getGun(Long id);

    PageResult<GunDO> getGunPage(GunPageReqVO pageReqVO);

    List<GunDO> getGunSimpleList();

    GunImportRespVO importGunList(List<GunImportExcelVO> importList, boolean updateSupport);

}
