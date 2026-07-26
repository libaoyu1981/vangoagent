package cn.iocoder.yudao.module.mdm.dal.dataobject.shift;

import cn.iocoder.yudao.framework.mybatis.core.dataobject.BaseDO;
import com.baomidou.mybatisplus.annotation.KeySequence;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
import lombok.EqualsAndHashCode;

import java.time.LocalDate;

/**
 * 班次 DO
 */
@TableName("mdm_shift")
@KeySequence("mdm_shift_seq")
@Data
@EqualsAndHashCode(callSuper = true)
public class ShiftDO extends BaseDO {

    @TableId
    private Long id;
    /**
     * 班次编码
     */
    private String shiftCode;
    /**
     * 班次名称
     */
    private String shiftName;
    /**
     * 交投零管名称
     */
    private String jtglName;
    /**
     * 开始时间 HH:mm:ss
     */
    private String startTime;
    /**
     * 结束时间 HH:mm:ss
     */
    private String endTime;
    /**
     * 营业日期
     */
    private LocalDate businessDate;

}
