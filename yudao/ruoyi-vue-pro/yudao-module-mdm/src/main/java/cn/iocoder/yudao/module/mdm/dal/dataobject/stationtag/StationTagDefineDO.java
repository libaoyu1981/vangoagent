package cn.iocoder.yudao.module.mdm.dal.dataobject.stationtag;

import cn.iocoder.yudao.framework.mybatis.core.dataobject.BaseDO;
import com.baomidou.mybatisplus.annotation.KeySequence;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
import lombok.EqualsAndHashCode;

/**
 * 标签定义 DO
 */
@TableName("mdm_station_tag_define")
@KeySequence("mdm_station_tag_define_seq")
@Data
@EqualsAndHashCode(callSuper = true)
public class StationTagDefineDO extends BaseDO {

    @TableId
    private Long id;
    /**
     * 所属分类ID
     */
    private Long categoryId;
    /**
     * 标签键（唯一）
     */
    private String tagKey;
    /**
     * 标签名称
     */
    private String tagName;
    /**
     * 数据类型: string/number/boolean/date/enum
     */
    private String dataType;
    /**
     * 枚举选项JSON（dataType=enum时）
     */
    private String enumOptions;
    /**
     * 单位
     */
    private String unit;
    /**
     * 描述
     */
    private String description;
    /**
     * 排序号
     */
    private Integer sort;
    /**
     * 状态: 0=停用 1=启用
     */
    private Integer status;

}
