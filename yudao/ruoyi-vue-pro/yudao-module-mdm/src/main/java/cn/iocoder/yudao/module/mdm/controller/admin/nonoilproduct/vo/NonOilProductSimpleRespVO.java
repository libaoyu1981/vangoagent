package cn.iocoder.yudao.module.mdm.controller.admin.nonoilproduct.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

@Schema(description = "管理后台 - 非油品精简 Response VO")
@Data
public class NonOilProductSimpleRespVO {

    @Schema(description = "编号")
    private Long id;

    @Schema(description = "商品条码")
    private String barcode;

    @Schema(description = "商品名称")
    private String productName;

}
