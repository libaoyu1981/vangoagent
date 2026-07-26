package cn.iocoder.yudao.module.mdm.controller.admin.member.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

@Schema(description = "管理后台 - 会员精简信息 Response VO")
@Data
public class MemberSimpleRespVO {

    @Schema(description = "编号")
    private Long id;
    @Schema(description = "客户编号")
    private String customerId;
    @Schema(description = "交投会员号")
    private String jtMemberNo;
    @Schema(description = "石化卡号")
    private String sinopecCardNo;

}
