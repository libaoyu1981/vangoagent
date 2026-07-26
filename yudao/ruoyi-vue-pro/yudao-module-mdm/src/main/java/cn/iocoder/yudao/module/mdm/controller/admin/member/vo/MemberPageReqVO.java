package cn.iocoder.yudao.module.mdm.controller.admin.member.vo;

import cn.iocoder.yudao.framework.common.pojo.PageParam;
import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;
import lombok.EqualsAndHashCode;

@Schema(description = "管理后台 - 会员分页查询 Request VO")
@Data
@EqualsAndHashCode(callSuper = true)
public class MemberPageReqVO extends PageParam {

    @Schema(description = "客户编号")
    private String customerId;
    @Schema(description = "会员类型")
    private Integer memberType;
    @Schema(description = "石化卡号")
    private String sinopecCardNo;
    @Schema(description = "状态")
    private Integer status;

}
