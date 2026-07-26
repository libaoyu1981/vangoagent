package cn.iocoder.yudao.module.mdm.controller.admin.paymethod.vo;

import cn.iocoder.yudao.framework.common.pojo.PageParam;
import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;
import lombok.EqualsAndHashCode;

@Schema(description = "管理后台 - 支付方式分页查询 Request VO")
@Data
@EqualsAndHashCode(callSuper = true)
public class PayMethodPageReqVO extends PageParam {

    @Schema(description = "支付编码")
    private String payCode;
    @Schema(description = "支付名称")
    private String payName;
    @Schema(description = "一级分类")
    private String categoryLevel1;
    @Schema(description = "状态")
    private Integer status;

}
