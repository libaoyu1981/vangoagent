package cn.iocoder.yudao.module.mdm.controller.admin.oilproduct.vo;

import cn.iocoder.yudao.framework.common.pojo.PageParam;
import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;
import lombok.EqualsAndHashCode;

@Schema(description = "管理后台 - 油品分页查询 Request VO")
@Data
@EqualsAndHashCode(callSuper = true)
public class OilProductPageReqVO extends PageParam {

    @Schema(description = "油品编码")
    private String oilCode;

    @Schema(description = "标准名称")
    private String standardName;

    @Schema(description = "油品类别")
    private String category;

    @Schema(description = "状态")
    private Integer status;

}
