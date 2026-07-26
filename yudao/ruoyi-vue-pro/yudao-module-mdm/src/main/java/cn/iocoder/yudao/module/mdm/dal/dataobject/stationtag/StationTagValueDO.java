package cn.iocoder.yudao.module.mdm.dal.dataobject.stationtag;

import cn.iocoder.yudao.framework.mybatis.core.dataobject.BaseDO;
import com.baomidou.mybatisplus.annotation.KeySequence;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
import lombok.EqualsAndHashCode;

/**
 * 标签值 DO
 */
@TableName("mdm_station_tag_value")
@KeySequence("mdm_station_tag_value_seq")
@Data
@EqualsAndHashCode(callSuper = true)
public class StationTagValueDO extends BaseDO {

    @TableId
    private Long id;
    /**
     * 油站编码
     */
    private String stationCode;
    /**
     * 标签定义ID
     */
    private Long tagId;
    /**
     * 标签值
     */
    private String tagValue;

}
