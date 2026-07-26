package cn.iocoder.yudao.module.mdm.dal.dataobject.stationtag;

import cn.iocoder.yudao.framework.mybatis.core.dataobject.BaseDO;
import com.baomidou.mybatisplus.annotation.KeySequence;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
import lombok.EqualsAndHashCode;

/**
 * 标签分类 DO
 */
@TableName("mdm_station_tag_category")
@KeySequence("mdm_station_tag_category_seq")
@Data
@EqualsAndHashCode(callSuper = true)
public class StationTagCategoryDO extends BaseDO {

    @TableId
    private Long id;
    /**
     * 分类名称
     */
    private String name;
    /**
     * 分类编码
     */
    private String code;
    /**
     * 排序号
     */
    private Integer sort;
    /**
     * 状态: 0=停用 1=启用
     */
    private Integer status;

}
