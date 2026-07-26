package cn.iocoder.yudao.module.mdm.dal.dataobject.nonoilproduct;

import cn.iocoder.yudao.framework.mybatis.core.dataobject.BaseDO;
import com.baomidou.mybatisplus.annotation.KeySequence;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
import lombok.EqualsAndHashCode;

import java.math.BigDecimal;

/**
 * 非油品 DO
 */
@TableName("mdm_non_oil_product")
@KeySequence("mdm_non_oil_product_seq")
@Data
@EqualsAndHashCode(callSuper = true)
public class NonOilProductDO extends BaseDO {

    @TableId
    private Long id;
    /**
     * 商品条码（EAN-13）
     */
    private String barcode;
    /**
     * 商品名称
     */
    private String productName;
    /**
     * 一级分类
     */
    private String categoryLevel1;
    /**
     * 二级分类
     */
    private String categoryLevel2;
    /**
     * 三级分类
     */
    private String categoryLevel3;
    /**
     * 单位
     */
    private String unit;
    /**
     * 税率
     */
    private BigDecimal taxRate;
    /**
     * 状态: 0=停用 1=启用
     */
    private Integer status;

}
