package cn.iocoder.yudao.module.mdm.convert.nonoilproduct;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.module.mdm.controller.admin.nonoilproduct.vo.NonOilProductRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.nonoilproduct.vo.NonOilProductSaveReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.nonoilproduct.vo.NonOilProductSimpleRespVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.nonoilproduct.NonOilProductDO;
import org.mapstruct.Mapper;
import org.mapstruct.factory.Mappers;

import java.util.List;

@Mapper
public interface NonOilProductConvert {

    NonOilProductConvert INSTANCE = Mappers.getMapper(NonOilProductConvert.class);

    NonOilProductDO convert(NonOilProductSaveReqVO bean);

    NonOilProductRespVO convert(NonOilProductDO bean);

    List<NonOilProductRespVO> convertList(List<NonOilProductDO> list);

    PageResult<NonOilProductRespVO> convertPage(PageResult<NonOilProductDO> page);

    NonOilProductSimpleRespVO convertSimple(NonOilProductDO bean);

    List<NonOilProductSimpleRespVO> convertSimpleList(List<NonOilProductDO> list);

}
