package cn.iocoder.yudao.module.mdm.dal.dataobject.member;

import cn.iocoder.yudao.framework.mybatis.core.dataobject.BaseDO;
import com.baomidou.mybatisplus.annotation.KeySequence;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
import lombok.EqualsAndHashCode;

/**
 * 会员 DO
 */
@TableName("mdm_member")
@KeySequence("mdm_member_seq")
@Data
@EqualsAndHashCode(callSuper = true)
public class MemberDO extends BaseDO {

    @TableId
    private Long id;
    /**
     * 客户编号
     */
    private String customerId;
    /**
     * 会员类型: 1=双会员 2=仅交投 3=仅石化卡 4=非会员
     */
    private Integer memberType;
    /**
     * 交投会员号
     */
    private String jtMemberNo;
    /**
     * 石化卡号
     */
    private String sinopecCardNo;
    /**
     * 联系方式
     */
    private String linkMethod;
    /**
     * 会员等级
     */
    private String memberLevel;
    /**
     * 状态: 0=停用 1=启用
     */
    private Integer status;

}
