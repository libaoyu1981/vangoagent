package cn.iocoder.yudao.module.mdm.controller.admin.nonoilproduct.vo;

import cn.iocoder.yudao.framework.common.pojo.PageParam;
import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;
import lombok.EqualsAndHashCode;

@Schema(description = "管理后台 - 非油品分页查询 Request VO")
@Data
@EqualsAndHashCode(callSuper = true)
public class NonOilProductPageReqVO extends PageParam {

    @Schema(description = "商品条码")
    private String barcode;
    @Schema(description = "商品名称")
    private String productName;
    @Schema(description = "一级分类")
    private String categoryLevel1;
    @Schema(description = "状态")
    private Integer status;

}
