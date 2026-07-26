package cn.iocoder.yudao.module.mdm.convert.stationtag;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.module.mdm.controller.admin.stationtagdefine.vo.StationTagDefineRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.stationtagdefine.vo.StationTagDefineSaveReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.stationtagdefine.vo.StationTagDefineSimpleRespVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.stationtag.StationTagDefineDO;
import org.mapstruct.Mapper;
import org.mapstruct.factory.Mappers;

import java.util.List;

@Mapper
public interface StationTagDefineConvert {

    StationTagDefineConvert INSTANCE = Mappers.getMapper(StationTagDefineConvert.class);

    StationTagDefineDO convert(StationTagDefineSaveReqVO bean);

    StationTagDefineRespVO convert(StationTagDefineDO bean);

    List<StationTagDefineRespVO> convertList(List<StationTagDefineDO> list);

    PageResult<StationTagDefineRespVO> convertPage(PageResult<StationTagDefineDO> page);

    StationTagDefineSimpleRespVO convertSimple(StationTagDefineDO bean);

    List<StationTagDefineSimpleRespVO> convertSimpleList(List<StationTagDefineDO> list);

}
