package cn.iocoder.yudao.module.mdm.convert.stationtag;

import cn.iocoder.yudao.module.mdm.controller.admin.stationtagcategory.vo.StationTagCategoryRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.stationtagcategory.vo.StationTagCategorySaveReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.stationtagcategory.vo.StationTagCategorySimpleRespVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.stationtag.StationTagCategoryDO;
import org.mapstruct.Mapper;
import org.mapstruct.factory.Mappers;

import java.util.List;

@Mapper
public interface StationTagCategoryConvert {

    StationTagCategoryConvert INSTANCE = Mappers.getMapper(StationTagCategoryConvert.class);

    StationTagCategoryDO convert(StationTagCategorySaveReqVO bean);

    StationTagCategoryRespVO convert(StationTagCategoryDO bean);

    List<StationTagCategoryRespVO> convertList(List<StationTagCategoryDO> list);

    StationTagCategorySimpleRespVO convertSimple(StationTagCategoryDO bean);

    List<StationTagCategorySimpleRespVO> convertSimpleList(List<StationTagCategoryDO> list);

}
