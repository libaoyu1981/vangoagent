package cn.iocoder.yudao.module.mdm.controller.admin.member.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import lombok.Data;

@Schema(description = "管理后台 - 会员创建/修改 Request VO")
@Data
public class MemberSaveReqVO {

    @Schema(description = "编号")
    private Long id;

    @Schema(description = "客户编号", requiredMode = Schema.RequiredMode.REQUIRED, example = "CUS_0001")
    @NotBlank(message = "客户编号不能为空")
    @Size(max = 20, message = "客户编号长度不能超过 20 个字符")
    private String customerId;

    @Schema(description = "会员类型: 1=双会员 2=仅交投 3=仅石化卡 4=非会员", requiredMode = Schema.RequiredMode.REQUIRED)
    @NotNull(message = "会员类型不能为空")
    private Integer memberType;

    @Schema(description = "交投会员号")
    @Size(max = 30, message = "交投会员号长度不能超过 30 个字符")
    private String jtMemberNo;

    @Schema(description = "石化卡号")
    @Size(max = 20, message = "石化卡号长度不能超过 20 个字符")
    private String sinopecCardNo;

    @Schema(description = "联系方式")
    @Size(max = 20, message = "联系方式长度不能超过 20 个字符")
    private String linkMethod;

    @Schema(description = "会员等级")
    @Size(max = 20, message = "会员等级长度不能超过 20 个字符")
    private String memberLevel;

    @Schema(description = "状态", example = "1")
    private Integer status;

}
