package cn.iocoder.yudao.module.mdm.convert.shift;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.module.mdm.controller.admin.shift.vo.ShiftRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.shift.vo.ShiftSaveReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.shift.vo.ShiftSimpleRespVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.shift.ShiftDO;
import org.mapstruct.Mapper;
import org.mapstruct.factory.Mappers;

import java.util.List;

@Mapper
public interface ShiftConvert {

    ShiftConvert INSTANCE = Mappers.getMapper(ShiftConvert.class);

    ShiftDO convert(ShiftSaveReqVO bean);

    ShiftRespVO convert(ShiftDO bean);

    List<ShiftRespVO> convertList(List<ShiftDO> list);

    PageResult<ShiftRespVO> convertPage(PageResult<ShiftDO> page);

    ShiftSimpleRespVO convertSimple(ShiftDO bean);

    List<ShiftSimpleRespVO> convertSimpleList(List<ShiftDO> list);

}
