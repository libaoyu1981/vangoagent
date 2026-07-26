package cn.iocoder.yudao.module.mdm.controller.admin.stationtagdefine.vo;

import cn.iocoder.yudao.framework.common.pojo.PageParam;
import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;
import lombok.EqualsAndHashCode;

@Schema(description = "管理后台 - 标签定义分页查询 Request VO")
@Data
@EqualsAndHashCode(callSuper = true)
public class StationTagDefinePageReqVO extends PageParam {

    @Schema(description = "所属分类ID")
    private Long categoryId;
    @Schema(description = "标签键")
    private String tagKey;
    @Schema(description = "标签名称")
    private String tagName;
    @Schema(description = "数据类型")
    private String dataType;
    @Schema(description = "状态")
    private Integer status;

}
