package cn.iocoder.yudao.module.mdm.service.tank;

import cn.hutool.core.collection.CollUtil;
import cn.hutool.core.util.StrUtil;
import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.common.util.object.BeanUtils;
import cn.iocoder.yudao.module.mdm.controller.admin.tank.vo.TankImportExcelVO;
import cn.iocoder.yudao.module.mdm.controller.admin.tank.vo.TankImportRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.tank.vo.TankPageReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.tank.vo.TankSaveReqVO;
import cn.iocoder.yudao.module.mdm.convert.tank.TankConvert;
import cn.iocoder.yudao.module.mdm.dal.dataobject.tank.TankDO;
import cn.iocoder.yudao.module.mdm.dal.mysql.tank.TankMapper;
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
public class TankServiceImpl implements TankService {

    @Resource
    private TankMapper tankMapper;

    @Override
    public Long createTank(TankSaveReqVO createReqVO) {
        validateTankCodeUnique(null, createReqVO.getTankCode());
        TankDO tank = TankConvert.INSTANCE.convert(createReqVO);
        tankMapper.insert(tank);
        return tank.getId();
    }

    @Override
    public void updateTank(TankSaveReqVO updateReqVO) {
        validateExists(updateReqVO.getId());
        validateTankCodeUnique(updateReqVO.getId(), updateReqVO.getTankCode());
        TankDO updateObj = TankConvert.INSTANCE.convert(updateReqVO);
        tankMapper.updateById(updateObj);
    }

    @Override
    public void deleteTank(Long id) {
        validateExists(id);
        tankMapper.deleteById(id);
    }

    @Override
    public void deleteTankList(List<Long> ids) {
        tankMapper.deleteBatchIds(ids);
    }

    @Override
    public TankDO getTank(Long id) {
        return tankMapper.selectById(id);
    }

    @Override
    public PageResult<TankDO> getTankPage(TankPageReqVO pageReqVO) {
        return tankMapper.selectPage(pageReqVO);
    }

    @Override
    public List<TankDO> getTankSimpleList() {
        return tankMapper.selectList();
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public TankImportRespVO importTankList(List<TankImportExcelVO> importList, boolean updateSupport) {
        if (CollUtil.isEmpty(importList)) {
            throw exception(TANK_IMPORT_LIST_IS_EMPTY);
        }

        TankImportRespVO respVO = TankImportRespVO.builder()
                .createTankCodes(new ArrayList<>())
                .updateTankCodes(new ArrayList<>())
                .failureTankCodes(new LinkedHashMap<>())
                .build();
        AtomicInteger index = new AtomicInteger(1);
        importList.forEach(importTank -> {
            int currentIndex = index.getAndIncrement();
            if (StrUtil.isBlank(importTank.getTankCode())) {
                respVO.getFailureTankCodes().put("第 " + currentIndex + " 行", "油罐编码不能为空");
                return;
            }

            TankDO existTank = tankMapper.selectByTankCode(importTank.getTankCode());
            if (existTank == null) {
                TankDO tank = BeanUtils.toBean(importTank, TankDO.class);
                tankMapper.insert(tank);
                respVO.getCreateTankCodes().add(importTank.getTankCode());
                return;
            }
            if (!updateSupport) {
                respVO.getFailureTankCodes().put(importTank.getTankCode(), "油罐编码已存在");
                return;
            }
            TankDO updateTank = BeanUtils.toBean(importTank, TankDO.class);
            updateTank.setId(existTank.getId());
            tankMapper.updateById(updateTank);
            respVO.getUpdateTankCodes().add(importTank.getTankCode());
        });
        return respVO;
    }

    private void validateExists(Long id) {
        if (tankMapper.selectById(id) == null) {
            throw exception(TANK_NOT_EXISTS);
        }
    }

    private void validateTankCodeUnique(Long id, String tankCode) {
        TankDO existing = tankMapper.selectByTankCode(tankCode);
        if (existing != null && !existing.getId().equals(id)) {
            throw exception(TANK_CODE_DUPLICATE, tankCode);
        }
    }

}
