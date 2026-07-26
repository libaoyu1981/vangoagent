package cn.iocoder.yudao.module.mdm.convert.tank;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.module.mdm.controller.admin.tank.vo.TankRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.tank.vo.TankSaveReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.tank.vo.TankSimpleRespVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.tank.TankDO;
import org.mapstruct.Mapper;
import org.mapstruct.factory.Mappers;

import java.util.List;

@Mapper
public interface TankConvert {

    TankConvert INSTANCE = Mappers.getMapper(TankConvert.class);

    TankDO convert(TankSaveReqVO bean);

    TankRespVO convert(TankDO bean);

    List<TankRespVO> convertList(List<TankDO> list);

    PageResult<TankRespVO> convertPage(PageResult<TankDO> page);

    TankSimpleRespVO convertSimple(TankDO bean);

    List<TankSimpleRespVO> convertSimpleList(List<TankDO> list);

}
