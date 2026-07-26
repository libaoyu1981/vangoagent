package cn.iocoder.yudao.module.mdm.controller.admin.nonoilproduct.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import lombok.Data;

import java.math.BigDecimal;

@Schema(description = "管理后台 - 非油品创建/修改 Request VO")
@Data
public class NonOilProductSaveReqVO {

    @Schema(description = "编号")
    private Long id;

    @Schema(description = "商品条码（EAN-13）", requiredMode = Schema.RequiredMode.REQUIRED, example = "6970640429988")
    @NotBlank(message = "商品条码不能为空")
    @Size(max = 13, message = "商品条码长度不能超过 13 个字符")
    private String barcode;

    @Schema(description = "商品名称", requiredMode = Schema.RequiredMode.REQUIRED)
    @NotBlank(message = "商品名称不能为空")
    @Size(max = 200, message = "商品名称长度不能超过 200 个字符")
    private String productName;

    @Schema(description = "一级分类")
    @Size(max = 50, message = "一级分类长度不能超过 50 个字符")
    private String categoryLevel1;

    @Schema(description = "二级分类")
    @Size(max = 50, message = "二级分类长度不能超过 50 个字符")
    private String categoryLevel2;

    @Schema(description = "三级分类")
    @Size(max = 50, message = "三级分类长度不能超过 50 个字符")
    private String categoryLevel3;

    @Schema(description = "单位")
    @Size(max = 20, message = "单位长度不能超过 20 个字符")
    private String unit;

    @Schema(description = "税率")
    private BigDecimal taxRate;

    @Schema(description = "状态", example = "1")
    private Integer status;

}
