package cn.iocoder.yudao.module.mdm.service.stationtag;

import cn.iocoder.yudao.module.mdm.controller.admin.stationtagcategory.vo.StationTagCategoryListReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.stationtagcategory.vo.StationTagCategorySaveReqVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.stationtag.StationTagCategoryDO;

import jakarta.validation.Valid;
import java.util.List;

public interface StationTagCategoryService {

    Long createCategory(@Valid StationTagCategorySaveReqVO createReqVO);

    void updateCategory(@Valid StationTagCategorySaveReqVO updateReqVO);

    void deleteCategory(Long id);

    StationTagCategoryDO getCategory(Long id);

    List<StationTagCategoryDO> getCategoryList(StationTagCategoryListReqVO reqVO);

    List<StationTagCategoryDO> getCategorySimpleList();

}
