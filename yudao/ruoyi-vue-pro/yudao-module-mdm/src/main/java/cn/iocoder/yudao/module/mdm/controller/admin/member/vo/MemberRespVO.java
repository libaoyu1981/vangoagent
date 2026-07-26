package cn.iocoder.yudao.module.mdm.controller.admin.member.vo;

import cn.idev.excel.annotation.ExcelProperty;
import cn.iocoder.yudao.framework.excel.core.annotations.DictFormat;
import cn.iocoder.yudao.framework.excel.core.convert.DictConvert;
import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

import java.time.LocalDateTime;

@Schema(description = "管理后台 - 会员 Response VO")
@Data
public class MemberRespVO {

    @ExcelProperty("编号")
    private Long id;

    @ExcelProperty("客户编号")
    private String customerId;

    @ExcelProperty(value = "会员类型", converter = DictConvert.class)
    @DictFormat("mdm_member_type")
    private Integer memberType;

    @ExcelProperty("交投会员号")
    private String jtMemberNo;

    @ExcelProperty("石化卡号")
    private String sinopecCardNo;

    @ExcelProperty("联系方式")
    private String linkMethod;

    @ExcelProperty("会员等级")
    private String memberLevel;

    @ExcelProperty(value = "状态", converter = DictConvert.class)
    @DictFormat("common_status")
    private Integer status;

    @ExcelProperty("创建时间")
    private LocalDateTime createTime;

}
