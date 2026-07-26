package cn.iocoder.yudao.module.mdm.service.ordermapping;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.module.mdm.controller.admin.ordermapping.vo.OrderMappingImportExcelVO;
import cn.iocoder.yudao.module.mdm.controller.admin.ordermapping.vo.OrderMappingImportRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.ordermapping.vo.OrderMappingPageReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.ordermapping.vo.OrderMappingSaveReqVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.ordermapping.OrderMappingDO;

import jakarta.validation.Valid;
import java.util.List;

public interface OrderMappingService {

    Long createOrderMapping(@Valid OrderMappingSaveReqVO createReqVO);

    void updateOrderMapping(@Valid OrderMappingSaveReqVO updateReqVO);

    void deleteOrderMapping(Long id);

    void deleteOrderMappingList(List<Long> ids);

    OrderMappingDO getOrderMapping(Long id);

    PageResult<OrderMappingDO> getOrderMappingPage(OrderMappingPageReqVO pageReqVO);

    List<OrderMappingDO> getOrderMappingSimpleList();

    OrderMappingImportRespVO importOrderMappingList(List<OrderMappingImportExcelVO> importList, boolean updateSupport);

}
