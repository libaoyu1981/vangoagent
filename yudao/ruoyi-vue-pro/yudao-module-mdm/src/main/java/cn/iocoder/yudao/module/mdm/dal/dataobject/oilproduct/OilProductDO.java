package cn.iocoder.yudao.module.mdm.dal.dataobject.oilproduct;

import cn.iocoder.yudao.framework.mybatis.core.dataobject.BaseDO;
import com.baomidou.mybatisplus.annotation.KeySequence;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
import lombok.EqualsAndHashCode;

/**
 * 油品 DO
 */
@TableName("mdm_oil_product")
@KeySequence("mdm_oil_product_seq")
@Data
@EqualsAndHashCode(callSuper = true)
public class OilProductDO extends BaseDO {

    @TableId
    private Long id;
    /**
     * 油品编码（中石化）
     */
    private String oilCode;
    /**
     * 标准名称
     */
    private String standardName;
    /**
     * 油品类别
     */
    private String category;
    /**
     * 交投零管名称
     */
    private String jtglName;
    /**
     * SAP名称
     */
    private String sapName;
    /**
     * 排放标准
     */
    private String emissionStandard;
    /**
     * 状态: 0=停用 1=启用
     */
    private Integer status;

}
