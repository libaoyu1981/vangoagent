package cn.iocoder.yudao.module.mdm.dal.dataobject.gun;

import cn.iocoder.yudao.framework.mybatis.core.dataobject.BaseDO;
import com.baomidou.mybatisplus.annotation.KeySequence;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
import lombok.EqualsAndHashCode;

/**
 * 油枪 DO
 */
@TableName("mdm_gun")
@KeySequence("mdm_gun_seq")
@Data
@EqualsAndHashCode(callSuper = true)
public class GunDO extends BaseDO {

    @TableId
    private Long id;
    /**
     * 油枪编码
     */
    private String gunCode;
    /**
     * 油枪序号
     */
    private String gunSeq;
    /**
     * 油站编码
     */
    private String stationCode;
    /**
     * 油罐编码
     */
    private String tankCode;
    /**
     * 油品编码
     */
    private String oilCode;
    /**
     * 交投零管名称
     */
    private String jtglName;
    /**
     * 状态: 0=停用 1=启用
     */
    private Integer status;

}
