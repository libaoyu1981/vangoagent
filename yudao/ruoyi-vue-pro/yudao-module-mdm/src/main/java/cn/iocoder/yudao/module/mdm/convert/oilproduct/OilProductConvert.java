package cn.iocoder.yudao.module.mdm.convert.oilproduct;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.module.mdm.controller.admin.oilproduct.vo.OilProductRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.oilproduct.vo.OilProductSaveReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.oilproduct.vo.OilProductSimpleRespVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.oilproduct.OilProductDO;
import org.mapstruct.Mapper;
import org.mapstruct.factory.Mappers;

import java.util.List;

@Mapper
public interface OilProductConvert {

    OilProductConvert INSTANCE = Mappers.getMapper(OilProductConvert.class);

    OilProductDO convert(OilProductSaveReqVO bean);

    OilProductRespVO convert(OilProductDO bean);

    List<OilProductRespVO> convertList(List<OilProductDO> list);

    PageResult<OilProductRespVO> convertPage(PageResult<OilProductDO> page);

    OilProductSimpleRespVO convertSimple(OilProductDO bean);

    List<OilProductSimpleRespVO> convertSimpleList(List<OilProductDO> list);

}
