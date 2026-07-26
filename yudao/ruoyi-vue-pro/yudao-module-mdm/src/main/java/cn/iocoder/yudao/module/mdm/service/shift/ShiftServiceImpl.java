package cn.iocoder.yudao.module.mdm.service.shift;

import cn.hutool.core.collection.CollUtil;
import cn.hutool.core.util.StrUtil;
import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.common.util.object.BeanUtils;
import cn.iocoder.yudao.module.mdm.controller.admin.shift.vo.ShiftImportExcelVO;
import cn.iocoder.yudao.module.mdm.controller.admin.shift.vo.ShiftImportRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.shift.vo.ShiftPageReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.shift.vo.ShiftSaveReqVO;
import cn.iocoder.yudao.module.mdm.convert.shift.ShiftConvert;
import cn.iocoder.yudao.module.mdm.dal.dataobject.shift.ShiftDO;
import cn.iocoder.yudao.module.mdm.dal.mysql.shift.ShiftMapper;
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
public class ShiftServiceImpl implements ShiftService {

    @Resource
    private ShiftMapper shiftMapper;

    @Override
    public Long createShift(ShiftSaveReqVO createReqVO) {
        validateShiftCodeUnique(null, createReqVO.getShiftCode());
        ShiftDO shift = ShiftConvert.INSTANCE.convert(createReqVO);
        shiftMapper.insert(shift);
        return shift.getId();
    }

    @Override
    public void updateShift(ShiftSaveReqVO updateReqVO) {
        validateExists(updateReqVO.getId());
        validateShiftCodeUnique(updateReqVO.getId(), updateReqVO.getShiftCode());
        ShiftDO updateObj = ShiftConvert.INSTANCE.convert(updateReqVO);
        shiftMapper.updateById(updateObj);
    }

    @Override
    public void deleteShift(Long id) {
        validateExists(id);
        shiftMapper.deleteById(id);
    }

    @Override
    public void deleteShiftList(List<Long> ids) {
        shiftMapper.deleteBatchIds(ids);
    }

    @Override
    public ShiftDO getShift(Long id) {
        return shiftMapper.selectById(id);
    }

    @Override
    public PageResult<ShiftDO> getShiftPage(ShiftPageReqVO pageReqVO) {
        return shiftMapper.selectPage(pageReqVO);
    }

    @Override
    public List<ShiftDO> getShiftSimpleList() {
        return shiftMapper.selectList();
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public ShiftImportRespVO importShiftList(List<ShiftImportExcelVO> importList, boolean updateSupport) {
        if (CollUtil.isEmpty(importList)) {
            throw exception(SHIFT_IMPORT_LIST_IS_EMPTY);
        }

        ShiftImportRespVO respVO = ShiftImportRespVO.builder()
                .createShiftCodes(new ArrayList<>())
                .updateShiftCodes(new ArrayList<>())
                .failureShiftCodes(new LinkedHashMap<>())
                .build();
        AtomicInteger index = new AtomicInteger(1);
        importList.forEach(importShift -> {
            int currentIndex = index.getAndIncrement();
            if (StrUtil.isBlank(importShift.getShiftCode())) {
                respVO.getFailureShiftCodes().put("第 " + currentIndex + " 行", "班次编码不能为空");
                return;
            }

            ShiftDO existShift = shiftMapper.selectByShiftCode(importShift.getShiftCode());
            if (existShift == null) {
                ShiftDO shift = BeanUtils.toBean(importShift, ShiftDO.class);
                shiftMapper.insert(shift);
                respVO.getCreateShiftCodes().add(importShift.getShiftCode());
                return;
            }
            if (!updateSupport) {
                respVO.getFailureShiftCodes().put(importShift.getShiftCode(), "班次编码已存在");
                return;
            }
            ShiftDO updateShift = BeanUtils.toBean(importShift, ShiftDO.class);
            updateShift.setId(existShift.getId());
            shiftMapper.updateById(updateShift);
            respVO.getUpdateShiftCodes().add(importShift.getShiftCode());
        });
        return respVO;
    }

    private void validateExists(Long id) {
        if (shiftMapper.selectById(id) == null) {
            throw exception(SHIFT_NOT_EXISTS);
        }
    }

    private void validateShiftCodeUnique(Long id, String shiftCode) {
        ShiftDO existing = shiftMapper.selectByShiftCode(shiftCode);
        if (existing != null && !existing.getId().equals(id)) {
            throw exception(SHIFT_CODE_DUPLICATE, shiftCode);
        }
    }

}
