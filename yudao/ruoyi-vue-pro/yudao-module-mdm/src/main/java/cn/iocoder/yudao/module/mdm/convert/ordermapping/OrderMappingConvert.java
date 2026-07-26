package cn.iocoder.yudao.module.mdm.convert.ordermapping;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.module.mdm.controller.admin.ordermapping.vo.OrderMappingRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.ordermapping.vo.OrderMappingSaveReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.ordermapping.vo.OrderMappingSimpleRespVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.ordermapping.OrderMappingDO;
import org.mapstruct.Mapper;
import org.mapstruct.factory.Mappers;

import java.util.List;

@Mapper
public interface OrderMappingConvert {

    OrderMappingConvert INSTANCE = Mappers.getMapper(OrderMappingConvert.class);

    OrderMappingDO convert(OrderMappingSaveReqVO bean);

    OrderMappingRespVO convert(OrderMappingDO bean);

    List<OrderMappingRespVO> convertList(List<OrderMappingDO> list);

    PageResult<OrderMappingRespVO> convertPage(PageResult<OrderMappingDO> page);

    OrderMappingSimpleRespVO convertSimple(OrderMappingDO bean);

    List<OrderMappingSimpleRespVO> convertSimpleList(List<OrderMappingDO> list);

}
