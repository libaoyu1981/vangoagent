package cn.iocoder.yudao.module.mdm.service.ordermapping;

import cn.hutool.core.collection.CollUtil;
import cn.hutool.core.util.StrUtil;
import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.common.util.object.BeanUtils;
import cn.iocoder.yudao.module.mdm.controller.admin.ordermapping.vo.OrderMappingImportExcelVO;
import cn.iocoder.yudao.module.mdm.controller.admin.ordermapping.vo.OrderMappingImportRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.ordermapping.vo.OrderMappingPageReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.ordermapping.vo.OrderMappingSaveReqVO;
import cn.iocoder.yudao.module.mdm.convert.ordermapping.OrderMappingConvert;
import cn.iocoder.yudao.module.mdm.dal.dataobject.ordermapping.OrderMappingDO;
import cn.iocoder.yudao.module.mdm.dal.mysql.ordermapping.OrderMappingMapper;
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
public class OrderMappingServiceImpl implements OrderMappingService {

    @Resource
    private OrderMappingMapper orderMappingMapper;

    @Override
    public Long createOrderMapping(OrderMappingSaveReqVO createReqVO) {
        validateUnifiedOrderIdUnique(null, createReqVO.getUnifiedOrderId());
        OrderMappingDO orderMapping = OrderMappingConvert.INSTANCE.convert(createReqVO);
        orderMappingMapper.insert(orderMapping);
        return orderMapping.getId();
    }

    @Override
    public void updateOrderMapping(OrderMappingSaveReqVO updateReqVO) {
        validateExists(updateReqVO.getId());
        validateUnifiedOrderIdUnique(updateReqVO.getId(), updateReqVO.getUnifiedOrderId());
        OrderMappingDO updateObj = OrderMappingConvert.INSTANCE.convert(updateReqVO);
        orderMappingMapper.updateById(updateObj);
    }

    @Override
    public void deleteOrderMapping(Long id) {
        validateExists(id);
        orderMappingMapper.deleteById(id);
    }

    @Override
    public void deleteOrderMappingList(List<Long> ids) {
        orderMappingMapper.deleteBatchIds(ids);
    }

    @Override
    public OrderMappingDO getOrderMapping(Long id) {
        return orderMappingMapper.selectById(id);
    }

    @Override
    public PageResult<OrderMappingDO> getOrderMappingPage(OrderMappingPageReqVO pageReqVO) {
        return orderMappingMapper.selectPage(pageReqVO);
    }

    @Override
    public List<OrderMappingDO> getOrderMappingSimpleList() {
        return orderMappingMapper.selectList();
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public OrderMappingImportRespVO importOrderMappingList(List<OrderMappingImportExcelVO> importList, boolean updateSupport) {
        if (CollUtil.isEmpty(importList)) {
            throw exception(ORDER_MAPPING_IMPORT_LIST_IS_EMPTY);
        }

        OrderMappingImportRespVO respVO = OrderMappingImportRespVO.builder()
                .createUnifiedOrderIds(new ArrayList<>())
                .updateUnifiedOrderIds(new ArrayList<>())
                .failureUnifiedOrderIds(new LinkedHashMap<>())
                .build();
        AtomicInteger index = new AtomicInteger(1);
        importList.forEach(importOrderMapping -> {
            int currentIndex = index.getAndIncrement();
            if (StrUtil.isBlank(importOrderMapping.getUnifiedOrderId())) {
                respVO.getFailureUnifiedOrderIds().put("第 " + currentIndex + " 行", "统一订单号不能为空");
                return;
            }

            OrderMappingDO existOrderMapping = orderMappingMapper.selectByUnifiedOrderId(importOrderMapping.getUnifiedOrderId());
            if (existOrderMapping == null) {
                OrderMappingDO orderMapping = BeanUtils.toBean(importOrderMapping, OrderMappingDO.class);
                orderMappingMapper.insert(orderMapping);
                respVO.getCreateUnifiedOrderIds().add(importOrderMapping.getUnifiedOrderId());
                return;
            }
            if (!updateSupport) {
                respVO.getFailureUnifiedOrderIds().put(importOrderMapping.getUnifiedOrderId(), "统一订单号已存在");
                return;
            }
            OrderMappingDO updateOrderMapping = BeanUtils.toBean(importOrderMapping, OrderMappingDO.class);
            updateOrderMapping.setId(existOrderMapping.getId());
            orderMappingMapper.updateById(updateOrderMapping);
            respVO.getUpdateUnifiedOrderIds().add(importOrderMapping.getUnifiedOrderId());
        });
        return respVO;
    }

    private void validateExists(Long id) {
        if (orderMappingMapper.selectById(id) == null) {
            throw exception(ORDER_MAPPING_NOT_EXISTS);
        }
    }

    private void validateUnifiedOrderIdUnique(Long id, String unifiedOrderId) {
        OrderMappingDO existing = orderMappingMapper.selectByUnifiedOrderId(unifiedOrderId);
        if (existing != null && !existing.getId().equals(id)) {
            throw exception(ORDER_MAPPING_UNIFIED_ORDER_ID_DUPLICATE, unifiedOrderId);
        }
    }

}
