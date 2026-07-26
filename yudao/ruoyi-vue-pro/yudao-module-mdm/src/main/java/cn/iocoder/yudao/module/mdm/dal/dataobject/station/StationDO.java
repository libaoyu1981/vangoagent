package cn.iocoder.yudao.module.mdm.dal.dataobject.station;

import cn.iocoder.yudao.framework.mybatis.core.dataobject.BaseDO;
import com.baomidou.mybatisplus.annotation.KeySequence;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
import lombok.EqualsAndHashCode;

import java.math.BigDecimal;

/**
 * 加油站 DO
 */
@TableName("mdm_station")
@KeySequence("mdm_station_seq")
@Data
@EqualsAndHashCode(callSuper = true)
public class StationDO extends BaseDO {

    @TableId
    private Long id;
    /**
     * 油站编码（中石化8位）
     */
    private String stationCode;
    /**
     * 标准全称
     */
    private String fullName;
    /**
     * 标准简称
     */
    private String shortName;
    /**
     * 系统简称
     */
    private String systemShortName;
    /**
     * 交投零管名称
     */
    private String jtglName;
    /**
     * 所属片区编码
     */
    private String areaCode;
    /**
     * 高速公路名称
     */
    private String highwayName;
    /**
     * 油站类型: 1=加油 2=加气 3=加氢 4=综合
     */
    private Integer stationType;
    /**
     * 1=服务区 2=停车区
     */
    private Integer serviceAreaType;
    /**
     * 经度
     */
    private BigDecimal longitude;
    /**
     * 纬度
     */
    private BigDecimal latitude;
    /**
     * 状态: 0=停用 1=启用
     */
    private Integer status;

}
