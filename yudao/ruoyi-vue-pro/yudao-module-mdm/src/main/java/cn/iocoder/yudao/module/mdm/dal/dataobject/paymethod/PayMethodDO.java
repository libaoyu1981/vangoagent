package cn.iocoder.yudao.module.mdm.dal.dataobject.paymethod;

import cn.iocoder.yudao.framework.mybatis.core.dataobject.BaseDO;
import com.baomidou.mybatisplus.annotation.KeySequence;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
import lombok.EqualsAndHashCode;

/**
 * 支付方式 DO
 */
@TableName("mdm_pay_method")
@KeySequence("mdm_pay_method_seq")
@Data
@EqualsAndHashCode(callSuper = true)
public class PayMethodDO extends BaseDO {

    @TableId
    private Long id;
    /**
     * 支付编码
     */
    private String payCode;
    /**
     * 支付名称
     */
    private String payName;
    /**
     * 一级分类
     */
    private String categoryLevel1;
    /**
     * 对账编码
     */
    private String reconcileCode;
    /**
     * 交投零管油品名称
     */
    private String jtglOilName;
    /**
     * 交投零管非油品名称
     */
    private String jtglNonOilName;
    /**
     * 状态: 0=停用 1=启用
     */
    private Integer status;

}
