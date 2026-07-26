package cn.iocoder.yudao.module.mdm.dal.dataobject.tank;

import cn.iocoder.yudao.framework.mybatis.core.dataobject.BaseDO;
import com.baomidou.mybatisplus.annotation.KeySequence;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
import lombok.EqualsAndHashCode;

/**
 * 油罐 DO
 */
@TableName("mdm_tank")
@KeySequence("mdm_tank_seq")
@Data
@EqualsAndHashCode(callSuper = true)
public class TankDO extends BaseDO {

    @TableId
    private Long id;
    /**
     * 油罐编码
     */
    private String tankCode;
    /**
     * 油罐名称
     */
    private String tankName;
    /**
     * 油站编码
     */
    private String stationCode;
    /**
     * 油品编码
     */
    private String oilCode;
    /**
     * 容量（升）
     */
    private Integer capacity;
    /**
     * 安全下限（升）
     */
    private Integer safetyLowerLimit;
    /**
     * 状态: 0=停用 1=启用
     */
    private Integer status;

}
