package cn.iocoder.yudao.module.mdm.dal.dataobject.ordermapping;

import cn.iocoder.yudao.framework.mybatis.core.dataobject.BaseDO;
import com.baomidou.mybatisplus.annotation.KeySequence;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
import lombok.EqualsAndHashCode;

import java.time.LocalDateTime;

/**
 * 订单编号映射 DO
 */
@TableName("mdm_order_mapping")
@KeySequence("mdm_order_mapping_seq")
@Data
@EqualsAndHashCode(callSuper = true)
public class OrderMappingDO extends BaseDO {

    @TableId
    private Long id;
    /**
     * 统一订单号
     */
    private String unifiedOrderId;
    /**
     * 来源系统
     */
    private String sourceSystem;
    /**
     * 原始订单号
     */
    private String originalOrderNo;
    /**
     * 订单类型
     */
    private String orderType;
    /**
     * 交易时间
     */
    private LocalDateTime transactionTime;
    /**
     * 石化交易流水号
     */
    private String sinopecTxnSeq;

}
