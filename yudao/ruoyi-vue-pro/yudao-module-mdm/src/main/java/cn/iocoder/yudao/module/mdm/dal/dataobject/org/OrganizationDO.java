package cn.iocoder.yudao.module.mdm.dal.dataobject.org;

import cn.iocoder.yudao.framework.mybatis.core.dataobject.BaseDO;
import com.baomidou.mybatisplus.annotation.KeySequence;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
import lombok.EqualsAndHashCode;

/**
 * 组织机构 DO
 */
@TableName("mdm_organization")
@KeySequence("mdm_organization_seq")
@Data
@EqualsAndHashCode(callSuper = true)
public class OrganizationDO extends BaseDO {

    /**
     * 编号
     */
    @TableId
    private Long id;
    /**
     * 组织编码
     */
    private String code;
    /**
     * 组织名称
     */
    private String name;
    /**
     * 层级: 1=总部 2=公司 3=片区
     */
    private Integer level;
    /**
     * 上级ID
     */
    private Long parentId;
    /**
     * 上级编码
     */
    private String parentCode;
    /**
     * SAP编码
     */
    private String sapCode;
    /**
     * 石化报表名称
     */
    private String sinopecName;
    /**
     * 状态: 0=停用 1=启用
     */
    private Integer status;
    /**
     * 排序号
     */
    private Integer sort;

}
