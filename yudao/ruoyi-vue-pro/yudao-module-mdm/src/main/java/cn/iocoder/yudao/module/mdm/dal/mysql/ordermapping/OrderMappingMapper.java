package cn.iocoder.yudao.module.mdm.dal.mysql.ordermapping;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.mybatis.core.mapper.BaseMapperX;
import cn.iocoder.yudao.framework.mybatis.core.query.LambdaQueryWrapperX;
import cn.iocoder.yudao.module.mdm.controller.admin.ordermapping.vo.OrderMappingPageReqVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.ordermapping.OrderMappingDO;
import org.apache.ibatis.annotations.Mapper;

@Mapper
public interface OrderMappingMapper extends BaseMapperX<OrderMappingDO> {

    default PageResult<OrderMappingDO> selectPage(OrderMappingPageReqVO reqVO) {
        return selectPage(reqVO, new LambdaQueryWrapperX<OrderMappingDO>()
                .likeIfPresent(OrderMappingDO::getUnifiedOrderId, reqVO.getUnifiedOrderId())
                .eqIfPresent(OrderMappingDO::getSourceSystem, reqVO.getSourceSystem())
                .eqIfPresent(OrderMappingDO::getOrderType, reqVO.getOrderType())
                .betweenIfPresent(OrderMappingDO::getTransactionTime, reqVO.getTransactionTime())
                .orderByDesc(OrderMappingDO::getId));
    }

    default OrderMappingDO selectByUnifiedOrderId(String unifiedOrderId) {
        return selectOne(OrderMappingDO::getUnifiedOrderId, unifiedOrderId);
    }

}
