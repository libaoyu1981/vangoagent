package cn.iocoder.yudao.module.mdm.service.stationtag;

import cn.iocoder.yudao.module.mdm.controller.admin.stationtagcategory.vo.StationTagCategoryListReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.stationtagcategory.vo.StationTagCategorySaveReqVO;
import cn.iocoder.yudao.module.mdm.convert.stationtag.StationTagCategoryConvert;
import cn.iocoder.yudao.module.mdm.dal.dataobject.stationtag.StationTagCategoryDO;
import cn.iocoder.yudao.module.mdm.dal.mysql.stationtag.StationTagCategoryMapper;
import cn.iocoder.yudao.module.mdm.dal.mysql.stationtag.StationTagDefineMapper;
import jakarta.annotation.Resource;
import org.springframework.stereotype.Service;
import org.springframework.validation.annotation.Validated;

import java.util.List;

import static cn.iocoder.yudao.framework.common.exception.util.ServiceExceptionUtil.exception;
import static cn.iocoder.yudao.module.mdm.enums.ErrorCodeConstants.*;

@Service
@Validated
public class StationTagCategoryServiceImpl implements StationTagCategoryService {

    @Resource
    private StationTagCategoryMapper stationTagCategoryMapper;

    @Resource
    private StationTagDefineMapper stationTagDefineMapper;

    @Override
    public Long createCategory(StationTagCategorySaveReqVO createReqVO) {
        validateCodeUnique(null, createReqVO.getCode());
        StationTagCategoryDO category = StationTagCategoryConvert.INSTANCE.convert(createReqVO);
        stationTagCategoryMapper.insert(category);
        return category.getId();
    }

    @Override
    public void updateCategory(StationTagCategorySaveReqVO updateReqVO) {
        validateExists(updateReqVO.getId());
        validateCodeUnique(updateReqVO.getId(), updateReqVO.getCode());
        StationTagCategoryDO updateObj = StationTagCategoryConvert.INSTANCE.convert(updateReqVO);
        stationTagCategoryMapper.updateById(updateObj);
    }

    @Override
    public void deleteCategory(Long id) {
        validateExists(id);
        // 校验是否有关联的标签定义
        if (stationTagDefineMapper.selectCountByCategoryId(id) > 0) {
            throw exception(STATION_TAG_CATEGORY_HAS_CHILDREN);
        }
        stationTagCategoryMapper.deleteById(id);
    }

    @Override
    public StationTagCategoryDO getCategory(Long id) {
        return stationTagCategoryMapper.selectById(id);
    }

    @Override
    public List<StationTagCategoryDO> getCategoryList(StationTagCategoryListReqVO reqVO) {
        return stationTagCategoryMapper.selectList(reqVO);
    }

    @Override
    public List<StationTagCategoryDO> getCategorySimpleList() {
        return stationTagCategoryMapper.selectList();
    }

    private void validateExists(Long id) {
        if (stationTagCategoryMapper.selectById(id) == null) {
            throw exception(STATION_TAG_CATEGORY_NOT_EXISTS);
        }
    }

    private void validateCodeUnique(Long id, String code) {
        StationTagCategoryDO existing = stationTagCategoryMapper.selectByCode(code);
        if (existing != null && !existing.getId().equals(id)) {
            throw exception(STATION_TAG_CATEGORY_CODE_DUPLICATE, code);
        }
    }

}
