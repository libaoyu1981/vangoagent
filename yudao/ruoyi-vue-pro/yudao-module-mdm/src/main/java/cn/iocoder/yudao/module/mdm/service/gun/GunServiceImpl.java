package cn.iocoder.yudao.module.mdm.service.gun;

import cn.hutool.core.collection.CollUtil;
import cn.hutool.core.util.StrUtil;
import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.common.util.object.BeanUtils;
import cn.iocoder.yudao.module.mdm.controller.admin.gun.vo.GunImportExcelVO;
import cn.iocoder.yudao.module.mdm.controller.admin.gun.vo.GunImportRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.gun.vo.GunPageReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.gun.vo.GunSaveReqVO;
import cn.iocoder.yudao.module.mdm.convert.gun.GunConvert;
import cn.iocoder.yudao.module.mdm.dal.dataobject.gun.GunDO;
import cn.iocoder.yudao.module.mdm.dal.mysql.gun.GunMapper;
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
public class GunServiceImpl implements GunService {

    @Resource
    private GunMapper gunMapper;

    @Override
    public Long createGun(GunSaveReqVO createReqVO) {
        validateGunCodeUnique(null, createReqVO.getGunCode());
        GunDO gun = GunConvert.INSTANCE.convert(createReqVO);
        gunMapper.insert(gun);
        return gun.getId();
    }

    @Override
    public void updateGun(GunSaveReqVO updateReqVO) {
        validateExists(updateReqVO.getId());
        validateGunCodeUnique(updateReqVO.getId(), updateReqVO.getGunCode());
        GunDO updateObj = GunConvert.INSTANCE.convert(updateReqVO);
        gunMapper.updateById(updateObj);
    }

    @Override
    public void deleteGun(Long id) {
        validateExists(id);
        gunMapper.deleteById(id);
    }

    @Override
    public void deleteGunList(List<Long> ids) {
        gunMapper.deleteBatchIds(ids);
    }

    @Override
    public GunDO getGun(Long id) {
        return gunMapper.selectById(id);
    }

    @Override
    public PageResult<GunDO> getGunPage(GunPageReqVO pageReqVO) {
        return gunMapper.selectPage(pageReqVO);
    }

    @Override
    public List<GunDO> getGunSimpleList() {
        return gunMapper.selectList();
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public GunImportRespVO importGunList(List<GunImportExcelVO> importList, boolean updateSupport) {
        if (CollUtil.isEmpty(importList)) {
            throw exception(GUN_IMPORT_LIST_IS_EMPTY);
        }

        GunImportRespVO respVO = GunImportRespVO.builder()
                .createGunCodes(new ArrayList<>())
                .updateGunCodes(new ArrayList<>())
                .failureGunCodes(new LinkedHashMap<>())
                .build();
        AtomicInteger index = new AtomicInteger(1);
        importList.forEach(importGun -> {
            int currentIndex = index.getAndIncrement();
            if (StrUtil.isBlank(importGun.getGunCode())) {
                respVO.getFailureGunCodes().put("第 " + currentIndex + " 行", "油枪编码不能为空");
                return;
            }

            GunDO existGun = gunMapper.selectByGunCode(importGun.getGunCode());
            if (existGun == null) {
                GunDO gun = BeanUtils.toBean(importGun, GunDO.class);
                gunMapper.insert(gun);
                respVO.getCreateGunCodes().add(importGun.getGunCode());
                return;
            }
            if (!updateSupport) {
                respVO.getFailureGunCodes().put(importGun.getGunCode(), "油枪编码已存在");
                return;
            }
            GunDO updateGun = BeanUtils.toBean(importGun, GunDO.class);
            updateGun.setId(existGun.getId());
            gunMapper.updateById(updateGun);
            respVO.getUpdateGunCodes().add(importGun.getGunCode());
        });
        return respVO;
    }

    private void validateExists(Long id) {
        if (gunMapper.selectById(id) == null) {
            throw exception(GUN_NOT_EXISTS);
        }
    }

    private void validateGunCodeUnique(Long id, String gunCode) {
        GunDO existing = gunMapper.selectByGunCode(gunCode);
        if (existing != null && !existing.getId().equals(id)) {
            throw exception(GUN_CODE_DUPLICATE, gunCode);
        }
    }

}
