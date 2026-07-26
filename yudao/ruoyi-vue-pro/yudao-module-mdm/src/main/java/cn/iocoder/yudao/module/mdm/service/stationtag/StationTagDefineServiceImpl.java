package cn.iocoder.yudao.module.mdm.service.stationtag;

import cn.hutool.core.collection.CollUtil;
import cn.hutool.core.util.StrUtil;
import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.common.util.object.BeanUtils;
import cn.iocoder.yudao.module.mdm.controller.admin.stationtagdefine.vo.StationTagDefineImportExcelVO;
import cn.iocoder.yudao.module.mdm.controller.admin.stationtagdefine.vo.StationTagDefineImportRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.stationtagdefine.vo.StationTagDefinePageReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.stationtagdefine.vo.StationTagDefineSaveReqVO;
import cn.iocoder.yudao.module.mdm.convert.stationtag.StationTagDefineConvert;
import cn.iocoder.yudao.module.mdm.dal.dataobject.stationtag.StationTagDefineDO;
import cn.iocoder.yudao.module.mdm.dal.mysql.stationtag.StationTagDefineMapper;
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
public class StationTagDefineServiceImpl implements StationTagDefineService {

    @Resource
    private StationTagDefineMapper stationTagDefineMapper;

    @Override
    public Long createDefine(StationTagDefineSaveReqVO createReqVO) {
        validateTagKeyUnique(null, createReqVO.getTagKey());
        StationTagDefineDO define = StationTagDefineConvert.INSTANCE.convert(createReqVO);
        stationTagDefineMapper.insert(define);
        return define.getId();
    }

    @Override
    public void updateDefine(StationTagDefineSaveReqVO updateReqVO) {
        validateExists(updateReqVO.getId());
        validateTagKeyUnique(updateReqVO.getId(), updateReqVO.getTagKey());
        StationTagDefineDO updateObj = StationTagDefineConvert.INSTANCE.convert(updateReqVO);
        stationTagDefineMapper.updateById(updateObj);
    }

    @Override
    public void deleteDefine(Long id) {
        validateExists(id);
        stationTagDefineMapper.deleteById(id);
    }

    @Override
    public void deleteDefineList(List<Long> ids) {
        stationTagDefineMapper.deleteBatchIds(ids);
    }

    @Override
    public StationTagDefineDO getDefine(Long id) {
        return stationTagDefineMapper.selectById(id);
    }

    @Override
    public PageResult<StationTagDefineDO> getDefinePage(StationTagDefinePageReqVO pageReqVO) {
        return stationTagDefineMapper.selectPage(pageReqVO);
    }

    @Override
    public List<StationTagDefineDO> getDefineSimpleList() {
        return stationTagDefineMapper.selectList();
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public StationTagDefineImportRespVO importDefineList(List<StationTagDefineImportExcelVO> importList, boolean updateSupport) {
        if (CollUtil.isEmpty(importList)) {
            throw exception(STATION_TAG_DEFINE_IMPORT_LIST_IS_EMPTY);
        }

        StationTagDefineImportRespVO respVO = StationTagDefineImportRespVO.builder()
                .createTagKeys(new ArrayList<>())
                .updateTagKeys(new ArrayList<>())
                .failureTagKeys(new LinkedHashMap<>())
                .build();
        AtomicInteger index = new AtomicInteger(1);
        importList.forEach(importDefine -> {
            int currentIndex = index.getAndIncrement();
            if (StrUtil.isBlank(importDefine.getTagKey())) {
                respVO.getFailureTagKeys().put("第 " + currentIndex + " 行", "标签键不能为空");
                return;
            }

            StationTagDefineDO existDefine = stationTagDefineMapper.selectByTagKey(importDefine.getTagKey());
            if (existDefine == null) {
                StationTagDefineDO define = BeanUtils.toBean(importDefine, StationTagDefineDO.class);
                stationTagDefineMapper.insert(define);
                respVO.getCreateTagKeys().add(importDefine.getTagKey());
                return;
            }
            if (!updateSupport) {
                respVO.getFailureTagKeys().put(importDefine.getTagKey(), "标签键已存在");
                return;
            }
            StationTagDefineDO updateDefine = BeanUtils.toBean(importDefine, StationTagDefineDO.class);
            updateDefine.setId(existDefine.getId());
            stationTagDefineMapper.updateById(updateDefine);
            respVO.getUpdateTagKeys().add(importDefine.getTagKey());
        });
        return respVO;
    }

    private void validateExists(Long id) {
        if (stationTagDefineMapper.selectById(id) == null) {
            throw exception(STATION_TAG_DEFINE_NOT_EXISTS);
        }
    }

    private void validateTagKeyUnique(Long id, String tagKey) {
        StationTagDefineDO existing = stationTagDefineMapper.selectByTagKey(tagKey);
        if (existing != null && !existing.getId().equals(id)) {
            throw exception(STATION_TAG_DEFINE_KEY_DUPLICATE, tagKey);
        }
    }

}
